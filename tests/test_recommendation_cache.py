"""Recommendation caching: the Redis result cache (with a fake Redis), its invalidation from
the Flask apps, and the SQL repository's in-memory catalogue cache."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session

import app.recommendation_cache as flask_cache
from recommendation_api.factory import create_app as create_api
from recommendation_api.service import RecommendationService
from recommendation_engine import RecommendationEngine, load_config
from recommendation_engine.cache import RecommendationCache
from recommendation_engine.data.sql_repository import SqlPurchaseRepository
from tests.recommendation_fixtures import product, purchases, repo
from tests.test_recommendation_api import SETTINGS, auth


class FakeRedis:
    """The few Redis commands the cache uses."""

    def __init__(self):
        self.data, self.ttl = {}, {}

    def get(self, key):
        return self.data.get(key)

    def hget(self, key, field):
        return self.data.get(key, {}).get(field)

    def hset(self, key, field, value):
        self.data.setdefault(key, {})[field] = value

    def expire(self, key, seconds):
        self.ttl[key] = seconds

    def incr(self, key):
        self.data[key] = str(int(self.data.get(key, "0")) + 1)
        return int(self.data[key])

    def pipeline(self):
        redis, calls = self, []

        class Pipe:
            def __getattr__(self, name):
                return lambda *a: calls.append((name, a))

            def execute(self):
                return [getattr(redis, name)(*a) for name, a in calls]
        return Pipe()


class DownRedis:
    def __getattr__(self, name):
        def fail(*a, **k):
            raise ConnectionError("redis is down")
        return fail


class CountingRepo:
    """Wraps an in-memory repository and counts recommendation runs."""

    def __init__(self, inner):
        self.inner, self.runs = inner, 0

    def customer_exists(self, customer_id):
        self.runs += 1
        return self.inner.customer_exists(customer_id)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def _repo(subscriptions=None):
    products = [product(f"P{i}", name=f"Item {i}") for i in range(3)]
    records = [r for i in range(3) for r in purchases("CUST-1", f"P{i}", [30 - i, 20 - i, 10 - i])]
    return CountingRepo(repo(records, products, customers=("CUST-1",), subscriptions=subscriptions))


def _service(cache, subscriptions=None):
    data = _repo(subscriptions)
    return RecommendationService(RecommendationEngine(repository=data, config=load_config()), cache=cache), data


# ------------------------------------------------------------------ result cache (API)
def test_second_request_is_served_from_the_cache():
    cache = RecommendationCache(FakeRedis(), ttl_seconds=300)
    service, data = _service(cache)
    first = service.get_recommendations("CUST-1", limit=10)
    second = service.get_recommendations("CUST-1", limit=10)
    assert data.runs == 1
    assert second == first
    assert cache.client.ttl == {"recs:v1:CUST-1:0": 300}


def test_limit_and_as_of_are_cached_separately():
    service, data = _service(RecommendationCache(FakeRedis()))
    service.get_recommendations("CUST-1", limit=10)
    service.get_recommendations("CUST-1", limit=2)
    service.get_recommendations("CUST-1", limit=2)
    assert data.runs == 2


def test_invalidate_recomputes():
    cache = RecommendationCache(FakeRedis())
    service, data = _service(cache)
    service.get_recommendations("CUST-1")
    cache.invalidate("CUST-1")
    service.get_recommendations("CUST-1")
    assert data.runs == 2


def test_result_computed_before_an_invalidation_is_never_served():
    cache = RecommendationCache(FakeRedis())
    gen, _ = cache.get("CUST-1", "v")        # a request starts...
    cache.invalidate("CUST-1")               # ...the customer subscribes meanwhile...
    cache.put("CUST-1", gen, "v", "stale")   # ...and the request stores its outdated result
    assert cache.get("CUST-1", "v") == ("1", None)


def test_redis_down_falls_back_to_the_database(caplog):
    service, data = _service(RecommendationCache(DownRedis()))
    assert service.get_recommendations("CUST-1").total_recommendations == 3
    assert service.get_recommendations("CUST-1").total_recommendations == 3
    assert data.runs == 2
    assert sum("Recommendation cache" in r.message for r in caplog.records) == 1   # rate-limited


def test_cached_response_is_identical_over_http():
    service, _ = _service(RecommendationCache(FakeRedis()))
    client = TestClient(create_api(SETTINGS, service=service), headers=auth())
    first = client.get("/api/v1/recommendations/me?limit=5")
    second = client.get("/api/v1/recommendations/me?limit=5")
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()


def test_errors_are_not_cached():
    service, data = _service(RecommendationCache(FakeRedis()))
    for _ in range(2):
        with pytest.raises(Exception):
            service.get_recommendations("NOBODY")
    assert data.runs == 2


def test_off_without_redis_url(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "")
    assert RecommendationCache.from_env() is None
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    monkeypatch.setenv("REC_CACHE_TTL_SECONDS", "42")
    cache = RecommendationCache.from_env()
    assert cache is not None and cache.ttl_seconds == 42
    assert cache.get("CUST-1", "v") == (None, None)     # nothing listening: a miss, quickly


# ------------------------------------------------------------------ invalidation (Flask)
@pytest.fixture
def fake_cache(monkeypatch):
    cache = RecommendationCache(FakeRedis())
    monkeypatch.setattr(flask_cache, "_cache", cache)
    monkeypatch.setattr(flask_cache, "_loaded", True)
    return cache


def _gen(cache, customer_id):
    return cache.client.get(f"recs:v1:gen:{customer_id}")


def test_marks_are_applied_on_commit_only(fake_cache):
    s = Session()
    flask_cache.mark_changed(s, "CUST-1")
    assert _gen(fake_cache, "CUST-1") is None
    s.commit()
    assert _gen(fake_cache, "CUST-1") == "1"
    s.commit()                                           # marks are used once
    assert _gen(fake_cache, "CUST-1") == "1"


@pytest.mark.parametrize("end", ["rollback", "close"])
def test_marks_are_dropped_without_a_commit(fake_cache, end):
    s = Session()
    s.begin()
    flask_cache.mark_changed(s, "CUST-1")
    getattr(s, end)()
    s.commit()
    assert _gen(fake_cache, "CUST-1") is None



from tests.test_subscriptions_api import app, auth as sub_auth, client, create  # noqa: E402,F401  (fixtures)
from subscription_db import ME, admin_engine, schema_engine, test_env  # noqa: E402,F401


def test_subscribe_and_cancel_clear_the_customers_cache(fake_cache, client, sub_auth):  # noqa: F811
    r = create(client, sub_auth)
    assert r.status_code == 201 and _gen(fake_cache, ME) == "1"
    url = f"/api/subscriptions/{r.json['subscription']['subscription_id']}"
    assert client.patch(url, json={"quantity": 3}, headers=sub_auth()).status_code == 200
    assert _gen(fake_cache, ME) == "1"                    # quantity doesn't change recommendations
    assert client.patch(url, json={"status": "PAUSED"}, headers=sub_auth()).status_code == 200
    assert _gen(fake_cache, ME) == "2"
    assert client.delete(url, headers=sub_auth()).status_code == 200
    assert _gen(fake_cache, ME) == "3"


def test_failed_subscribe_does_not_clear_it(fake_cache, client, sub_auth):  # noqa: F811
    assert create(client, sub_auth).status_code == 201
    assert create(client, sub_auth).status_code == 409    # already subscribed
    assert _gen(fake_cache, ME) == "1"


# ------------------------------------------------------------------ catalogue cache (SQL)
from tests.test_database_integration import engine, loaded, sources  # noqa: E402,F401,F811


def _count_queries(engine):
    counter = {"n": 0}

    @event.listens_for(engine, "before_cursor_execute")
    def count(*_):
        counter["n"] += 1
    return counter


def test_catalogue_cache_saves_queries_and_keeps_results(loaded):  # noqa: F811
    config = load_config()
    plain = RecommendationEngine(repository=SqlPurchaseRepository(loaded), config=config)
    cached_repo = SqlPurchaseRepository(loaded, catalog_cache_seconds=600)
    cached = RecommendationEngine(repository=cached_repo, config=config)
    expected = plain.generate_recommendations("CUST-0001", limit=10)

    assert cached.generate_recommendations("CUST-0001", limit=10) == expected   # fills the cache
    queries = _count_queries(loaded)
    plain.generate_recommendations("CUST-0001", limit=10)
    uncached = queries["n"]
    assert cached.generate_recommendations("CUST-0001", limit=10) == expected
    # customer, latest date and products come from memory; history (+ subscriptions) are read
    assert queries["n"] - uncached == uncached - 3


def test_catalogue_cache_is_off_by_default_and_unknown_customers_are_not_remembered(loaded):  # noqa: F811
    queries = _count_queries(loaded)
    repo_ = SqlPurchaseRepository(loaded)
    repo_.get_latest_purchase_date(), repo_.get_latest_purchase_date()
    assert queries["n"] == 2
    cached = SqlPurchaseRepository(loaded, catalog_cache_seconds=600)
    assert not cached.customer_exists("NOBODY") and not cached.customer_exists("NOBODY")
    assert queries["n"] == 4
