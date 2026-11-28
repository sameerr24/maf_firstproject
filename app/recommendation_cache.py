"""Clears a customer's cached recommendations (Redis, see recommendation_engine/cache.py)
once a change that affects them is committed.

Recommendations leave out products the customer subscribes to, so subscribing, cancelling
or changing a subscription's status marks the customer on the session; after the commit
(website, Telegram bot or admin app alike) their cached results are dropped. A rollback
or close without a commit drops the marks. Does nothing when REDIS_URL is unset.
"""

from __future__ import annotations

from sqlalchemy import event
from sqlalchemy.orm import Session

from recommendation_engine.cache import RecommendationCache

_KEY = "recommendations_changed"
_cache: RecommendationCache | None = None
_loaded = False


def _get_cache() -> RecommendationCache | None:
    global _cache, _loaded
    if not _loaded:
        _cache, _loaded = RecommendationCache.from_env(), True
    return _cache


def mark_changed(session: Session, customer_id: str) -> None:
    session.info.setdefault(_KEY, set()).add(customer_id)


@event.listens_for(Session, "after_commit")
def _invalidate_after_commit(session: Session) -> None:
    customers = session.info.pop(_KEY, None)
    if customers and (cache := _get_cache()) is not None:
        for customer_id in customers:
            cache.invalidate(customer_id)


@event.listens_for(Session, "after_transaction_end")
def _forget_when_transaction_ends(session: Session, transaction) -> None:
    """Rolled back or closed without a commit: forget the marks (after_commit ran first if it
    committed). Savepoints ending inside the transaction don't count."""
    if transaction.parent is None:
        session.info.pop(_KEY, None)
