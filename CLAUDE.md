# CLAUDE.md: Smart Reorder & Subscription Shopping

Rules and quick facts for AI coding agents and new contributors. **For what the system is and
how every flow works, read [docs/PROJECT_OVERVIEW.md](docs/PROJECT_OVERVIEW.md) first.** For
setup and configuration, see `README.md`; for deep detail, see the documents linked in §14
of the overview.

## 1. What this is

A grocery reorder service. It learns how often each customer buys everyday products,
recommends what to reorder (quantity and frequency) and lets them subscribe. Before every
delivery the customer must **approve** it in chat (Telegram, standing in for WhatsApp) or on
the website. **Nothing is ever ordered or charged without that approval**; keep it that way.

## 2. Ownership (two developers, one repo: GitHub `sameerr24/maf_firstproject`)

| Area | Owner | Folders |
|---|---|---|
| Data pipeline, database layer, validator | Sameer | `scripts/`, `database/`, `config/`, `data/` |
| Recommendation engine + FastAPI service | Sameer | `recommendation_engine/`, `recommendation_api/` |
| Customer auth (phone OTP, tokens), shared by both APIs | Sameer | `customer_auth/`, `app/auth.py` |
| Subscriptions, scheduler, notifications, orders, payments, admin | Shubham | `app/` (except `app/auth.py`), `admin-frontend/`, `migrations/`, most of `docs/` |
| Customer website | shared | `frontend/`: check `git log` on a file before changing it |

Don't change the other person's area without saying so. Keep these interfaces stable:
`database/models.py`, `database/connection.py` (`make_engine`), `app/auth.py`
(`login_required`), and the engine's `generate_recommendations()`.

## 3. Running things

**Always use the project venv: `.venv/bin/python`.** Anaconda's Python on this machine lacks
`psycopg`, so every database request fails with HTTP 500.

```bash
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn recommendation_api.main:app --reload --port 8000   # FastAPI, docs at /docs
.venv/bin/flask --app run run --port 5001        # customer Flask API (macOS AirPlay takes 5000)
.venv/bin/flask --app run telegram-poll          # Telegram bot, ONE machine only
.venv/bin/python run_admin.py                    # admin API, 127.0.0.1:5002
cd frontend && npm run dev                       # customer website :5173
cd admin-frontend && npm run dev                 # admin website 127.0.0.1:5174
.venv/bin/python scripts/run_recommendations.py --customer-id CUST-0001 [--json]
.venv/bin/python scripts/validate_database.py    # read-only health report
.venv/bin/python -m pytest -q                    # ~640 tests
```

`.env` is git-ignored (template: `.env.example`). **Never print, log or commit its values.**
`AUTH_SECRET_KEY` must be identical for FastAPI and Flask, and on both developers' machines.

## 4. Shared Supabase database: rules

- `DATABASE_URL` is the **shared** Supabase database used by both developers. Treat it as
  production:
  - no `load_data.py --replace`, no `DROP`, no bulk `DELETE`;
  - `POST /api/dev/run-scheduler` (time travel) changes real rows and sends real messages.
- Schema changes are hand-applied SQL migrations in `migrations/sql/` (numbered, applied once,
  agreed between both developers). `create_database.py` only creates missing tables.
- **Connection limit:** the session pooler (port 5432) allows only **15 clients in total**,
  shared by both machines. When it's full, every request fails (`EMAXCONNSESSION`; FastAPI
  says "temporarily unavailable", Flask returns 500).
  - `make_engine` keeps 1 idle connection per engine, with a peak of 3.
  - The FastAPI service uses one shared engine on the transaction pooler (6543, via
    `transaction_pooler_url()`).
  - Flask must stay on 5432, because the scheduler holds a session-level advisory lock.
  - Don't create extra engines per feature.
- Tests never touch `DATABASE_URL`. They use `TEST_DATABASE_URL` (a **local** database whose
  name contains `test`), refuse to run against the main database, and create a throwaway
  `pytest_<hex>` schema per test.

## 5. Facts that are easy to get wrong

- The purchase history is **synthetic**: 100 customers `CUST-0001`…`CUST-0100` and 20
  products, with 180 days of history ending **2026-11-15** (the engine's reference date).
- The engine learns from `orders.source = 'manual'` only; subscription orders are excluded on
  purpose (no feedback loop). Products with a live subscription are not recommended.
- `products.price` is the regular price; `discount_price` is the **subscriber price**, the one
  subscriptions charge.
- `orders.order_datetime` is **naive IST** (a CHECK ties `order_date` to it); `timestamptz`
  columns store UTC. Business timezone: `app/timeutil.py`.
- Access tokens are 15-minute HS256 JWTs; refresh tokens are rotating, hashed and kept in an
  HttpOnly cookie. Flask gets the customer from `g.customer_id`; **never** read
  `customer_id` from the request body or query. Another customer's data → 403 (FastAPI) /
  404 (Flask).
- Error shapes: FastAPI `{"error": {"code", "message", "request_id", "details?"}}`; Flask
  `{"error": {"code", "message", ...details merged}}`.
- Every chat/web reply goes through the same service functions; the first answer wins and the
  other gets 409 `delivery_finalised`. Don't add a second code path for one channel.
- Razorpay is **test mode only** (`rzp_test_` keys); no delivery is ever charged
  automatically.
- BigBasket image URLs return 403 on other sites; the website uses local copies or category
  tiles.

## 6. Conventions

- Python 3.12, SQLAlchemy 2 typed ORM, psycopg 3, Pydantic v2. Money is `Decimal`/`NUMERIC`,
  never float.
- No hardcoded credentials, customer IDs, product names or categories in logic. Tuning values
  go in `recommendation_engine/config/scoring_config.json` or `app/constants.py`.
- The engine stays framework-independent (a test enforces it). Keep routes thin and put the
  logic in the engine or service layers.
- New behaviour needs tests; database tests follow the throwaway-schema pattern
  (`tests/subscription_db.py`).
- When behaviour changes, update `docs/PROJECT_OVERVIEW.md` (and the detailed doc for that
  area) in the same change.

## 7. Git

- `git pull` on `main` before starting. Work on a branch and open a PR to `main`; Shubham
  reviews and squash-merges.
- Never commit `.env`, `node_modules/`, `frontend/dist/` or `__pycache__/`.
- Commit messages end with a `Co-Authored-By` line when an AI helped.
