"""PostgreSQL/Supabase implementation of ``PurchaseRepository``.

Reuses the project's existing database layer: ``database.connection.make_engine`` (reads
DATABASE_URL from .env, handles the Supabase pooler) and the table definitions in
``database.models``. It imports nothing from Flask (``app/``) or FastAPI.

Purchase history = ``orders JOIN order_items`` restricted to the configured
``orders.source`` values (by default only 'manual', so subscription-generated orders
are excluded). The ``subscriptions`` table belongs to the Flask subscriptions module; it
is read with plain SQL, and if it does not exist (e.g. a local database) no products
are treated as subscribed.

``catalog_cache_seconds`` (off by default) keeps data that rarely changes in memory for that
long: the product catalogue, the latest purchase date and which customers exist. The
recommendation API turns it on, which saves three of a request's five round trips to the
remote database. Purchase history and live subscriptions are always read fresh.
"""

from __future__ import annotations

import datetime as dt
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Iterable, Iterator

from sqlalchemy import bindparam, func, inspect, select, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

from database.models import Customer, Order, OrderItem, Product
from recommendation_engine.data.purchase_data import ProductInfo, PurchaseRecord
from recommendation_engine.errors import DataSourceError


class SqlPurchaseRepository:
    def __init__(self, engine: Engine | Connection | None = None, *, order_sources: Iterable[str] = ("manual",),
                 inactive_subscription_statuses: Iterable[str] = ("CANCELLED",),
                 catalog_cache_seconds: float = 0):
        if engine is None:
            from database.connection import make_engine  # reads DATABASE_URL lazily
            engine = make_engine()
        self.connection = engine if isinstance(engine, Connection) else None
        self.engine = engine.engine if self.connection is not None else engine
        self.order_sources = tuple(order_sources)
        self.inactive_subscription_statuses = tuple(inactive_subscription_statuses)
        self._has_subscriptions: bool | None = None
        self.catalog_cache_seconds = catalog_cache_seconds
        self._cache: dict[str, tuple[float, Any]] = {}
        self._known_customers: dict[str, float] = {}
        self._cache_lock = threading.Lock()
        self._pinned: ContextVar[Connection | None] = ContextVar(f"pinned_connection_{id(self)}", default=None)

    # -------------------------------------------------------------- helpers
    @contextmanager
    def session(self) -> Iterator[None]:
        """Run every call inside this block on ONE pooled connection.

        The engine uses it for each recommendation request: against a remote Supabase
        database this saves a pool checkout (ping + rollback round trips) per query.
        Safe with concurrent requests: the pinned connection is stored in a ContextVar.
        """
        if self._pinned.get() is not None:  # nested: reuse the outer connection
            yield
            return
        if self.connection is not None:
            token = self._pinned.set(self.connection)
            try:
                yield
            finally:
                self._pinned.reset(token)
            return
        try:
            conn = self.engine.connect()
        except SQLAlchemyError as e:
            raise DataSourceError(f"database connection failed ({type(e).__name__})") from e
        token = self._pinned.set(conn)
        try:
            yield
        finally:
            self._pinned.reset(token)
            conn.close()

    def _run(self, fn):
        try:
            pinned = self._pinned.get()
            if pinned is not None:
                return fn(pinned)
            if self.connection is not None:
                return fn(self.connection)
            with self.engine.connect() as conn:
                return fn(conn)
        except SQLAlchemyError as e:
            # Keep the driver message out of client responses; callers log it.
            raise DataSourceError(f"database query failed ({type(e).__name__})") from e

    def _cached(self, key: str, load: Callable[[], Any]) -> Any:
        """``load()`` at most once per ``catalog_cache_seconds`` (every time when the cache is off)."""
        if self.catalog_cache_seconds <= 0:
            return load()
        now = time.monotonic()
        with self._cache_lock:
            hit = self._cache.get(key)
        if hit is not None and hit[0] > now:
            return hit[1]
        value = load()                      # outside the lock: a race only means one extra query
        with self._cache_lock:
            self._cache[key] = (now + self.catalog_cache_seconds, value)
        return value

    def clear_cache(self) -> None:
        with self._cache_lock:
            self._cache.clear()
            self._known_customers.clear()

    # -------------------------------------------------------------- interface
    def customer_exists(self, customer_id: str) -> bool:
        if self.catalog_cache_seconds > 0:
            with self._cache_lock:
                known_until = self._known_customers.get(customer_id, 0)
            if known_until > time.monotonic():
                return True
        stmt = select(Customer.customer_id).where(Customer.customer_id == customer_id)
        exists = self._run(lambda c: c.execute(stmt).first() is not None)
        if exists and self.catalog_cache_seconds > 0:   # only "yes" is remembered: new customers show up at once
            with self._cache_lock:
                self._known_customers[customer_id] = time.monotonic() + self.catalog_cache_seconds
        return exists

    def get_purchase_records(self, customer_id: str) -> list[PurchaseRecord]:
        stmt = (
            select(OrderItem.order_item_id, OrderItem.order_id, Order.customer_id, OrderItem.product_id,
                   Order.order_date, OrderItem.quantity)
            .join(Order, Order.order_id == OrderItem.order_id)
            .where(Order.customer_id == customer_id, Order.source.in_(self.order_sources))
        )
        rows = self._run(lambda c: c.execute(stmt).all())
        return [PurchaseRecord(order_item_id=r.order_item_id, order_id=r.order_id, customer_id=r.customer_id,
                               product_id=r.product_id, order_date=r.order_date, quantity=r.quantity)
                for r in rows]

    def get_products(self, product_ids: Iterable[str]) -> dict[str, ProductInfo]:
        ids = sorted(set(product_ids))
        if not ids:
            return {}
        if self.catalog_cache_seconds > 0:             # the whole catalogue is small: cache all of it
            catalogue = self._cached("products", lambda: self._load_products(None))
            return {pid: catalogue[pid] for pid in ids if pid in catalogue}
        return self._load_products(ids)

    def _load_products(self, ids: list[str] | None) -> dict[str, ProductInfo]:
        stmt = select(Product.product_id, Product.product_name, Product.brand, Product.product_type,
                      Product.category, Product.subcategory, Product.consumption_pattern, Product.pack_size,
                      Product.image_url, Product.replenishable, Product.price, Product.discount_price)
        if ids is not None:
            stmt = stmt.where(Product.product_id.in_(ids))
        rows = self._run(lambda c: c.execute(stmt).all())
        return {r.product_id: ProductInfo(**r._asdict()) for r in rows}

    def get_latest_purchase_date(self) -> dt.date | None:
        stmt = select(func.max(Order.order_date)).where(Order.source.in_(self.order_sources))
        return self._cached("latest_purchase_date", lambda: self._run(lambda c: c.execute(stmt).scalar()))

    def get_live_subscription_product_ids(self, customer_id: str) -> set[str]:
        def query(conn):
            if self._has_subscriptions is None:
                self._has_subscriptions = inspect(conn).has_table("subscriptions")
            if not self._has_subscriptions:
                return set()
            sql = "SELECT DISTINCT product_id FROM subscriptions WHERE customer_id = :customer_id"
            params: dict = {"customer_id": customer_id}
            stmt = text(sql)
            if self.inactive_subscription_statuses:
                stmt = text(sql + " AND status NOT IN :inactive").bindparams(bindparam("inactive", expanding=True))
                params["inactive"] = list(self.inactive_subscription_statuses)
            return {row[0] for row in conn.execute(stmt, params)}
        return self._run(query)
