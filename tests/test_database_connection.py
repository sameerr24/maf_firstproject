from database.connection import make_engine, transaction_pooler_url


def test_engine_pool_is_capped_by_default():
    engine = make_engine("postgresql+psycopg://user:password@localhost/database")
    try:
        assert engine.pool.size() == 1          # idle connections kept open
        assert engine.pool._max_overflow == 2   # peak 3 per engine
    finally:
        engine.dispose()


def test_engine_pool_size_can_be_overridden():
    engine = make_engine("postgresql+psycopg://user:password@localhost/database",
                         pool_size=4, max_overflow=1)
    try:
        assert engine.pool.size() == 4
        assert engine.pool._max_overflow == 1
    finally:
        engine.dispose()


def test_transaction_pooler_url_switches_supabase_session_port():
    url = transaction_pooler_url(
        "postgresql+psycopg://u:p@aws-1-ap-southeast-1.pooler.supabase.com:5432/postgres?sslmode=require")
    assert url.port == 6543
    assert url.query["sslmode"] == "require"


def test_transaction_pooler_url_leaves_other_databases_alone():
    assert transaction_pooler_url("postgresql+psycopg://u:p@localhost:5432/db").port == 5432
    assert transaction_pooler_url("postgresql+psycopg://u:p@db.example.supabase.co:5432/postgres").port == 5432

