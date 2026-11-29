# Smart Reorder & Subscription Shopping

A grocery reordering service that predicts **when** each customer will need to reorder
everyday products (milk, rice, toothpaste, ...) and lets them
subscribe to them. Nothing is ever ordered or charged without the customer's explicit
approval of each delivery.

- **Recommendations.** For each customer, an engine ranks the products they already buy
  by how soon they will need them, with a suggested quantity and a plain-language reason.
- **Subscriptions.** A customer subscribes to a product with a quantity, a frequency and
  a delivery slot, and can pause, skip, change or cancel it.
- **Approval before every delivery.** The day before each delivery the customer gets a
  reminder in chat with **Approve**, **Skip** and **Stop** buttons. The same choices
  appear on the website. No reply by the deadline means the delivery is skipped.
- **Stock-aware.** A delivery the stock can't cover is held until the admin restocks, or
  the customer is told it is out of stock. They are never charged for it.
- **Admin panel** (local only). Inventory and restocking, deliveries at risk, delaying or
  skipping a delivery for operational reasons, and cancellation requests the customer
  confirms.
- **Autopay** through Razorpay UPI (test mode), and a one-time ₹1 subscription fee that is
  recorded on the first order but not collected.

The chat channel is a **Telegram bot**, standing in for WhatsApp (see
[docs/WHATSAPP_TEMPLATES.md](docs/WHATSAPP_TEMPLATES.md) for the message templates).

---

## Architecture

```
 Customer browser                                Admin browser (same machine only)
 frontend/  React + Vite  :5173                  admin-frontend/  React + Vite  127.0.0.1:5174
     │                 │                                     │
     │ sign-in,        │ subscriptions, deliveries,          │ inventory, at-risk,
     │ recommendations │ orders, Autopay                     │ delay/skip, cancellation requests
     ▼                 ▼                                     ▼
 Recommendation API   Customer API (Flask)  :5001        Admin API (Flask)  127.0.0.1:5002
 FastAPI  :8000       app/  + scheduler (optional)       app/admin/   no login, localhost only
 recommendation_api/       │        ▲                            │
     │                     │        │ button taps                │
     ▼                     │   Telegram bot (long polling)       │
 recommendation_engine/    │   flask --app run telegram-poll     │
     │  ▲                  │                                     │
     │  └── Redis :6379 (optional result cache)                  │
     ▼                     ▼                                     ▼
            Supabase PostgreSQL (one shared database, DATABASE_URL)
```

| Component | Folder | Runs as | Port |
|---|---|---|---|
| Customer website | `frontend/` | `npm run dev` | 5173 |
| Recommendation API (FastAPI) | `recommendation_api/`, `recommendation_engine/` | `python -m recommendation_api` | 8000 |
| Customer API (Flask): subscriptions, deliveries, orders, payments, scheduler | `app/` | `flask --app run run --port 5001` | 5001 |
| Telegram bot | `app/notifications/telegram_bot.py` | `flask --app run telegram-poll` | (none) |
| Admin API (Flask) | `app/admin/` | `python run_admin.py` | 127.0.0.1:5002 |
| Admin website | `admin-frontend/` | `npm run dev` | 127.0.0.1:5174 |
| Redis (optional) | (none) | `redis-server` | 6379 |

Sign-in is by phone OTP (MSG91) through the recommendation API. It issues one
short-lived token that both the FastAPI and Flask apps accept (`customer_auth/`).

---

## Repository layout

```
app/                     Flask: customer API, admin API, scheduler, Telegram bot
  subscriptions/         subscriptions, deliveries, scheduler jobs, cancellation requests
  admin/                 admin API (inventory, at-risk, delay/skip, cancellation requests)
  notifications/         Telegram bot, message templates, chat sync
  payments/              Razorpay Autopay (test mode)
  orders/, products/     order history, product page
  models/                SQLAlchemy models for the app-managed tables
recommendation_engine/   the recommendation algorithm (no web framework), caches
recommendation_api/      FastAPI service: recommendations and phone sign-in
customer_auth/           tokens, MSG91 verification, refresh sessions (shared by both APIs)
database/                connection handling and the core table models
frontend/                customer website (React + Vite)
admin-frontend/          admin website (React + Vite)
migrations/sql/          SQL migrations for the shared database
scripts/                 data pipeline, database setup, sample-data seeding, engine CLI
data/                    raw catalogue, processed products, synthetic purchase history
tests/                   pytest suite (unit tests, plus PostgreSQL tests on a local database)
docs/                    design notes and decision logs
```

---

## Setup

**Needs:** Python 3.10 or later, Node.js 22 or later, and the shared `.env` values from
a teammate. A local PostgreSQL is only needed for the database tests. Redis is optional.

```bash
git clone <repo-url> && cd maf_firstproject

python3 -m venv .venv
source .venv/bin/activate            # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

(cd frontend && npm install)
(cd admin-frontend && npm install)

cp .env.example .env                 # then fill it in (see Configuration below)
```

Use the project's `.venv` for every Python command. Other Python installs (e.g. Anaconda)
may lack the PostgreSQL driver and fail with HTTP 500.

---

## Running it locally

One terminal per process, from the repository root:

```bash
# 1. Recommendation API and sign-in              http://localhost:8000/docs
.venv/bin/python -m recommendation_api

# 2. Customer API (Flask)                        http://localhost:5001/api/health
.venv/bin/flask --app run run --port 5001
#    for time travel, start it with DEV_ENDPOINTS=1 (see below)

# 3. Telegram bot: needs TELEGRAM_BOT_TOKEN; run it on ONE machine only
.venv/bin/flask --app run telegram-poll

# 4. Customer website                            http://localhost:5173
cd frontend && npm run dev

# 5. Admin API and website (optional)            http://127.0.0.1:5174
.venv/bin/python run_admin.py
cd admin-frontend && npm run dev

# 6. Redis (optional; speeds up recommendations)
redis-server --bind 127.0.0.1 --save ""
```

- **Restart after changing `.env`.** The apps read it only at startup; the Flask reloader
  only watches code files.
- **Only one Telegram bot at a time.** Telegram delivers each update to a single poller,
  so two machines polling with the same token steal each other's button taps.
- **Port 5000** is taken by AirPlay Receiver on macOS, hence 5001.

### Scheduler and time travel

The scheduler sends reminders (the day before a delivery), skips unanswered ones, and
releases or expires stock holds.

- **Automatic:** set `SCHEDULER_ENABLED=1` in `.env`. It then runs inside the customer API
  every `SCHEDULER_INTERVAL_MINUTES` (default 5). It is off by default.
- **On demand (testing):** start the customer or admin API with `DEV_ENDPOINTS=1` and run the
  scheduler as if it were another moment:

  ```bash
  curl -X POST "http://localhost:5001/api/dev/run-scheduler?now=2027-03-05T09:00"
  ```

  All business dates follow `now`. This writes to the shared database and messages linked
  customers, so tell your teammate first.

### Receiving messages on Telegram

A customer receives reminders only when all three hold:
- their account has a phone number;
- messaging consent (`customers.whatsapp_opt_in`) is on;
- they have linked the bot by opening it, tapping **Start** and sharing their phone number
  (it must match `customers.phone_e164`).

New registrations start with consent off; it is turned on in the database for test
accounts.

---

## Configuration

All settings live in `.env` (git-ignored; never commit it). `.env.example` lists them
with explanations. The main ones:

| Variable | Used by | Notes |
|---|---|---|
| `DATABASE_URL` | all apps, scripts | the shared Supabase database (session pooler URL) |
| `TEST_DATABASE_URL` | tests | a **local** database whose name contains `test` |
| `AUTH_SECRET_KEY` | both APIs | **required**, at least 32 characters; signs sign-in tokens |
| `MSG91_WIDGET_ID`, `MSG91_TOKEN_AUTH`, `MSG91_AUTHKEY` | recommendation API | phone OTP sign-in; `MSG91_AUTHKEY` stays server-side |
| `FLASK_SECRET_KEY` | Flask | any long random string |
| `TELEGRAM_BOT_TOKEN` | Flask, bot | from @BotFather; unset means messages are only logged |
| `SCHEDULER_ENABLED`, `SCHEDULER_INTERVAL_MINUTES` | customer API | background scheduler; off by default |
| `DEV_ENDPOINTS` | customer and admin APIs | enables time travel; never in production |
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET` | customer API | **test keys only** (`rzp_test_...`) |
| `REDIS_URL`, `REC_CACHE_TTL_SECONDS` | recommendation API, Flask | optional result cache; unset turns it off |
| `REC_API_CATALOG_CACHE_SECONDS` | recommendation API | in-memory catalogue cache (default 600; 0 = off) |
| `ADMIN_PORT`, `ADMIN_CORS_ORIGINS` | admin API | defaults 5002 and the admin website's origins |

Frontends: `VITE_RECOMMENDATION_API` in `frontend/.env.local` and `VITE_ADMIN_API_URL` in
`admin-frontend/.env.local`, if the defaults don't fit.

---

## Database

The team shares **one Supabase PostgreSQL database**. Everyone runs the same code against
it with their own `.env`.

- **Core tables** (products, customers, orders, order_items, customer_product_profiles)
  come from the data pipeline: `scripts/create_database.py` creates them and
  `scripts/load_data.py` loads the CSVs. See [docs/DATA_PIPELINE.md](docs/DATA_PIPELINE.md).
- **App tables** (subscriptions, delivery occurrences, inventory, messages, Telegram links,
  auth sessions, Autopay, ...) are managed by SQL migrations. `migrations/sql/002` to `009`
  are **already applied** on the shared database. Apply new ones once, in order, in the
  Supabase SQL editor, and only after agreeing with your teammate.
- **Sample data:** `scripts/seed_demo_data.py` fills names, fictional phone numbers and
  stock levels (`--dry-run` shows what would change).

**Rules for the shared database:**
- **Never run `load_data.py --replace` against it.** It replaces everyone's data,
  including subscriptions and orders created in the app.
- **Tests never touch it.** They refuse to run against `DATABASE_URL`.
- **Connection limit.** Supabase's session pooler allows 15 connections in total. Each
  database pool is capped at 3 (the recommendation API has two), so two people running
  the full stack at once can hit the limit (`EMAXCONNSESSION`). Raise the pool size in
  Supabase, or stop the apps you don't need.

---

## Tests

```bash
.venv/bin/pytest -q                  # backend: engine, APIs, scheduler, bot, admin, caching
(cd frontend && npm test)            # customer website helpers
(cd admin-frontend && npm test)      # admin website helpers
```

- The PostgreSQL tests need `TEST_DATABASE_URL` pointing at a **local** database. Each test
  gets a throwaway schema. Without it they are skipped and everything else still runs.
- Tests never use the real Telegram bot, Razorpay or your Redis.

---

## Documentation

| Document | What's in it |
|---|---|
| [docs/PROJECT_OVERVIEW.md](docs/PROJECT_OVERVIEW.md) | **start here:** the whole system end to end (problem, architecture, stack, data, every flow, Q&A) |
| [docs/RECOMMENDATION_ENGINE.md](docs/RECOMMENDATION_ENGINE.md) | the engine: methodology, scoring, configuration, API, auth |
| [docs/DATA_PIPELINE.md](docs/DATA_PIPELINE.md) | the catalogue, synthetic purchase history, database schema, shared-database rules |
| [docs/SUBSCRIPTIONS_CONTEXT.md](docs/SUBSCRIPTIONS_CONTEXT.md) | subscriptions, scheduler, Autopay, decision log |
| [docs/ADMIN_PANEL_CONTEXT.md](docs/ADMIN_PANEL_CONTEXT.md) | admin panel design: stock holds, delay/skip, cancellation requests |
| [docs/WHATSAPP_TEMPLATES.md](docs/WHATSAPP_TEMPLATES.md) | every customer message and its buttons |
| [admin-frontend/README.md](admin-frontend/README.md) | running the admin panel |

---

## Current limitations

- **Payments are simulated.** Razorpay runs in test mode, and the ₹1 fee is recorded but
  never collected.
- **The admin panel has no login yet.** It is only reachable from the machine it runs on.
- **Telegram stands in for WhatsApp.**
- **Not deployed yet.** Everything runs on a developer's machine, so the bot and the
  scheduler stop when it sleeps. Telegram keeps button taps for 24 hours, and the
  scheduler catches up on its next run.
- **Product images:** the catalogue's BigBasket image URLs refuse other sites, so the
  website shows downloaded images (`scripts/download_product_images.py`) or a category
  illustration.
