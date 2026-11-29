"""FastAPI dependencies. The service (and its database engine) is created once per app,
on first use, so importing or starting the app never needs the database."""

from __future__ import annotations

import threading

from fastapi import Request

from customer_auth.msg91 import MSG91Client, MSG91Settings
from customer_auth.service import CustomerAuthService
from customer_auth.storage import AuthStore
from database.connection import make_engine, transaction_pooler_url
from recommendation_api.service import RecommendationService
from recommendation_engine import RecommendationEngine, load_config
from recommendation_engine.cache import RecommendationCache
from recommendation_engine.data.sql_repository import SqlPurchaseRepository

_lock = threading.Lock()
_engine_lock = threading.Lock()


def get_engine(request: Request):
    """One engine per app, shared by recommendations and customer auth.

    This service only runs short, independent transactions (no session state, no advisory
    locks), so on Supabase it uses the *transaction* pooler (port 6543). That keeps it out of
    the session pooler's small client limit (15), which the Flask apps and both developers'
    machines share.
    """
    state = request.app.state
    engine = getattr(state, "db_engine", None)
    if engine is None:
        with _engine_lock:
            engine = getattr(state, "db_engine", None)
            if engine is None:
                engine = make_engine(transaction_pooler_url())
                state.db_engine = engine
    return engine


def get_recommendation_service(request: Request) -> RecommendationService:
    state = request.app.state
    service = getattr(state, "recommendation_service", None)
    if service is None:
        engine = get_engine(request)
        with _lock:
            service = getattr(state, "recommendation_service", None)
            if service is None:
                config = load_config(state.settings.scoring_config_path)
                repository = SqlPurchaseRepository(
                    engine,
                    order_sources=config.history.order_sources,
                    inactive_subscription_statuses=config.eligibility.inactive_subscription_statuses,
                    catalog_cache_seconds=state.settings.catalog_cache_seconds)
                service = RecommendationService(RecommendationEngine(repository=repository, config=config),
                                                cache=RecommendationCache.from_env())
                state.recommendation_service = service
    return service


def get_customer_auth_service(request: Request) -> CustomerAuthService:
    state = request.app.state
    service = getattr(state, "customer_auth_service", None)
    if service is None:
        engine = get_engine(request)
        with _lock:
            service = getattr(state, "customer_auth_service", None)
            if service is None:
                service = CustomerAuthService(state.settings.auth, AuthStore(engine), get_msg91_client(request))
                state.customer_auth_service = service
    return service


def get_msg91_client(request: Request) -> MSG91Client:
    state = request.app.state
    client = getattr(state, "msg91_client", None)
    if client is None:
        client = MSG91Client(MSG91Settings(
            widget_id=state.settings.msg91_widget_id,
            token_auth=state.settings.msg91_token_auth,
            authkey=state.settings.msg91_authkey,
        ))
        state.msg91_client = client
    return client
