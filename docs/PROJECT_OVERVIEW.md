# Smart Reorder & Subscription Shopping: Project Overview

One document for the whole system, end to end: the problem, the architecture, the stack, the
data and every implemented flow. Use it to answer questions about the project and as the
source for a presentation. For full detail, follow the links in §14.

Status as of 2026-11-29. Everything below is implemented and tested (637 automated tests)
unless it is listed under "Limitations" (§13).

---

## 1. Problem statement

Grocery customers buy the same everyday products (milk, rice, toothpaste, detergent, ...)
again and again, at fairly regular intervals. Today they have to remember to reorder each
one. They run out, place many small orders and lose time.

Fixed "subscribe and save" plans don't solve this well:
- the customer has to guess the right quantity and frequency;
- deliveries arrive automatically, so a customer who is away or still has stock gets charged
  anyway, and this is why customers cancel.

**Goal:** learn each customer's real buying rhythm from their order history, suggest
**what** to reorder, **how much** and **how often**, and let them subscribe in one step,
while keeping the customer in control. **Nothing is ever ordered or charged without the
customer approving that specific delivery.**

## 2. The solution at a glance

| Capability | What the customer or admin experiences |
|---|---|
| **Personalised recommendations** | A ranked grid of the products the customer already buys, ordered by how soon they will need them, with a suggested quantity, a frequency and a plain-language "Why this?" |
| **One-step subscription** | "Subscribe now" opens a form pre-filled with the recommended quantity and frequency (editable), a delivery slot and the subscriber price. |
| **Approval before every delivery** | The day before each delivery, a chat reminder (Telegram, designed for WhatsApp) with **Approve / Skip / Stop**. The same choices appear on the website. No reply by 21:00 means the delivery is skipped, never charged. |
| **Flexible control** | Pause/resume, skip the next delivery, delay one delivery by 1 or 2 days, change quantity/frequency/slot, cancel. |
| **Phone OTP sign-in** | Login and registration with a one-time code sent to the phone (MSG91). |
| **Autopay (test mode)** | Razorpay UPI Autopay mandate enrollment, shared by all of a customer's subscriptions. |
| **Stock-aware deliveries** | If stock can't cover a delivery, it is *held* so the admin can restock in time. The customer is only told "out of stock" if that doesn't happen, and is never charged. |
| **Admin panel** | Inventory and restocking, deliveries at risk, operational delay/skip, cancellation requests that the customer must confirm. |
| **Order history** | Every manual and subscription order, newest first. |

## 3. System architecture

```
 Customer browser                                   Admin browser (same machine only)
 frontend/ React + Vite :5173                       admin-frontend/ React + Vite 127.0.0.1:5174
   │ OTP sign-in,         │ subscriptions, reminders,            │ inventory, at-risk,
   │ recommendations      │ orders, Autopay                      │ delay/skip, cancel requests
   ▼                      ▼                                      ▼
 Recommendation API     Customer API (Flask) :5001             Admin API (Flask) 127.0.0.1:5002
 FastAPI :8000          app/  + APScheduler (every 5 min)      app/admin/  (no login, localhost only)
 recommendation_api/       │      ▲        │                          │
 customer_auth/ (OTP,      │      │        └─ Razorpay (test mode)    │
  tokens) ── MSG91         │      │ button taps                       │
   │                       │   Telegram bot (long polling)            │
   ▼                       │   flask --app run telegram-poll          │
 recommendation_engine/ ◄──┘ (Flask also calls the engine in-process for the subscription draft)
   │  ▲
   │  └── Redis :6379 (optional result cache)
   ▼
                 Supabase PostgreSQL (one shared database)
```

**Five runtime pieces, one database:**

| Component | Folder | Port | Role |
|---|---|---|---|
| Customer website | `frontend/` | 5173 | sign-in, recommendations, subscribe, subscriptions dashboard, pending reminders, order history |
| Recommendation API (FastAPI) | `recommendation_api/`, `recommendation_engine/`, `customer_auth/` | 8000 | OTP login/registration, tokens, ranked recommendations |
| Customer API (Flask) | `app/` | 5001 | products, subscriptions, deliveries, orders, payments, scheduler |
| Telegram bot | `app/notifications/telegram_bot.py` | — | sends reminders, handles button taps (long polling, so no public URL) |
| Admin API + website | `app/admin/`, `admin-frontend/` | 5002 / 5174 | stock and delivery operations, bound to 127.0.0.1 only |

**Key architectural decisions:**
- **Two backends, one token.** FastAPI owns recommendations and sign-in. Flask owns
  subscriptions and operations. Both accept the same signed access token, so the browser
  signs in once.
- **The engine is framework-independent.** `recommendation_engine/` imports neither Flask nor
  FastAPI (a test enforces this). It is called by the FastAPI service, a CLI script and, in
  process, by Flask to pre-fill the subscription draft. There is only one implementation of
  the algorithm.
- **The database is the integration point.** No service calls another over HTTP. The
  scheduler, bot, website and admin panel all work on the same rows, using row locks and
  "first answer wins" rules.
- **The chat channel is pluggable.** `get_sender()` returns the Telegram sender when a bot
  token is set, otherwise a logging sender. A WhatsApp Cloud API sender would plug in the
  same way.

## 4. Tech stack

| Layer | Technology |
|---|---|
| Language | Python 3.12, JavaScript (ES modules) |
| Recommendation API | FastAPI, Pydantic v2, Uvicorn |
| Customer and admin APIs | Flask 3, APScheduler 3 (in-process scheduler) |
| Data / ORM | SQLAlchemy 2 (typed ORM), psycopg 3, pandas, numpy |
| Database | PostgreSQL on **Supabase** (Singapore region), local PostgreSQL 18 for tests |
| Cache | Redis (optional, recommendation results) |
| Auth | MSG91 OTP Widget (phone verification), PyJWT (HS256 access tokens), rotating refresh tokens, `phonenumbers` / `libphonenumber-js` |
| Payments | Razorpay UPI Autopay (test mode only) |
| Notifications | Telegram Bot API (stand-in for WhatsApp Business Cloud API, templates drafted) |
| Frontends | React 19, Vite 8, no router library (hash routes), plain CSS with design tokens |
| Testing | pytest (637 tests; database tests in a throwaway schema per test), httpx test client |
| Dev tooling | Postman collection for scheduler time travel |

## 5. Data

### 5.1 Source data and synthetic history
- **Catalogue:** `BigBasket.csv` (public catalogue, never modified) → **20 products**, one per
  everyday product type: milk, bread, eggs, butter, curd, rice, atta, cooking oil, tea,
  coffee, biscuits, instant noodles, shampoo, toothpaste, bathing soap, detergent,
  dishwashing liquid, onion, potato, tomato.
- **Purchase history is synthetic,** because no real order data was available. It is generated
  reproducibly (fixed seed) by `scripts/generate_synthetic_transactions.py`:
  - **100 customers** (`CUST-0001` … `CUST-0100`) and **180 days** of history ending
    **2026-11-15**, which gives **4,075 orders** and **12,494 order lines**;
  - **7 behaviour segments:** regular, weekly, bulk, irregular, new, lapsed,
    basket_consolidator;
  - per product: a base interval (milk every 2 days, rice every 30, shampoo every 40, ...), a
    base quantity, randomness (lognormal) and an adoption rate, scaled by household size.
- **Pipeline:** preprocess the catalogue → generate transactions → create tables → load →
  validate (`scripts/validate_database.py`, a read-only health report that compares the
  database with the CSVs).

### 5.2 Database tables (Supabase PostgreSQL)

| Group | Tables |
|---|---|
| Core (data pipeline) | `products` (regular `price`, subscriber `discount_price`, `consumption_pattern`, `replenishable`, `pack_size`), `customers` (+ name, `phone_e164`, messaging opt-in, `preferred_weekday`), `orders` (`source` = `manual` or `subscription`, `delivery_slot`), `order_items`, `customer_product_profiles` (generator ground truth, used only for evaluation) |
| Subscriptions | `subscriptions`, `delivery_occurrences` (one row per delivery cycle), `inventory`, `inventory_movements` (every stock change), `cancellation_requests` |
| Messaging | `telegram_links` (customer ↔ chat), `whatsapp_messages` (log of every chat message, Telegram included; dedupe key) |
| Auth | `customer_auth_refresh_tokens` (hashed, rotating), `customer_auth_rate_limits` |
| Payments | `customer_autopay_mandates` (Razorpay customer, order, payment, token, status) |

Schema changes go through hand-applied SQL migrations (`migrations/sql/002`–`009`). Integrity
is enforced in the database: CHECKs such as `line_total = quantity × unit_price` and
`order_date = date(order_datetime)`, a composite product foreign key, a partial unique index
that allows only one live subscription per customer and product, and
`UNIQUE(subscription_id, scheduled_date)`. Money is always `NUMERIC`/`Decimal`. RLS is on with
no policies (Supabase's public API is blocked; the apps connect as the owner).

## 6. Recommendation engine

**Input:** the customer's `manual` orders only. Subscription orders are excluded, so a
subscription's own cadence never feeds back into its recommendation.
**Output:** a ranked list (default 10, max 50) with scores, status, quantity and explanation.

**Pipeline per customer:**
1. **Reference date** ("today") = the newest order in the data (2026-11-15), or an `as_of`
   date for time travel and backtests.
2. **Purchase occasions:** all lines of one product in one order, and same-day orders, are
   merged into one occasion. Dirty rows (bad or future dates, duplicates, bad quantities) are
   skipped and counted.
3. **Eligibility:** the product was bought before, is `replenishable` and has **no live
   subscription**.
4. **Expected interval:** a recency-weighted median of the days between occasions
   (weight = 0.5^(age/6), so recent gaps count more).
5. **Scores** (each from 0 to 1):

| Score | Formula | Meaning |
|---|---|---|
| **Due** | `clamp(days_since_last / expected_interval, 0, 1)` | how close the next purchase is |
| **Habit** | `min(1, occasions / threshold[pattern])` (daily perishables 10, staples 4, ...) | how established the habit is |
| **Consistency** | `1 / (1 + coefficient_of_variation)` | how regular the intervals are |
| **Lapse factor** | 1, or decays to as low as 0.1 once `days_since > max(2×expected, expected+7)` | demotes abandoned habits |

   **Final score = (0.5·Due + 0.3·Habit + 0.2·Consistency) × lapse factor.**
   Scores that can't be measured use documented fallbacks (Due 0.0, Consistency 0.5).
6. **Status label:** Not Due Yet (< 0.5), Due Soon (< 0.8), Approaching Due (< 1), Due,
   Overdue (more than 1.25× the interval), Lapsed, Insufficient History.
7. **Suggested quantity:** the median packs per occasion, rounded half up. Quantity never
   affects the score.
8. **Explanation:** generated from the numbers, e.g. "You usually reorder about every 2 days
   and last bought it 3 days ago, so it is overdue for a reorder."
9. **Ranking:** sort by final score and cut to the limit.

All weights and thresholds live in `recommendation_engine/config/scoring_config.json`, which is
validated on load. A backtest (predicting each customer–product pair's latest interval) gave
about **25 % median error**.

**Performance:** product catalogue cache (in memory), optional Redis cache of whole results
(invalidated when a customer subscribes or cancels), and one database connection per request.

## 7. Sign-in and security (phone OTP)

```
Browser ──1. get widget config──► FastAPI
Browser ──2. phone + OTP──► MSG91 Widget ──► MSG91 access token (in the browser)
Browser ──3. POST /auth/login or /auth/register {access token, phone}──► FastAPI
FastAPI ──4. verify the access token server-side──► MSG91 (secret authkey, never in the browser)
FastAPI ──5. check the verified phone = the submitted phone, apply rate limits
FastAPI ──6. 15-minute JWT access token (JSON) + 30-day refresh token (HttpOnly cookie)
Browser ──7. Authorization: Bearer <JWT>──► FastAPI and Flask (same AUTH_SECRET_KEY)
```

- **Login:** the verified phone must match an existing `customers.phone_e164`.
  **Register:** creates a new customer (`behaviour_segment = new`, no messaging consent yet).
- **Access token:** an HS256 JWT signed with `AUTH_SECRET_KEY` (at least 32 characters,
  placeholders rejected) and valid for 15 minutes. Both APIs verify it locally.
- **Refresh token:** opaque and stored only as a hash. It is rotated on every refresh, and
  reusing an old one revokes the whole token family. It's kept in an HttpOnly,
  SameSite=Strict cookie (Secure outside local development). Logout revokes it.
- **Rate limits** (stored in the database, so they work across processes): 20 attempts per IP
  and 5 per phone per 15 minutes.
- **Authorization:** the customer ID always comes from the token, never from the request.
  Another customer's data returns 403 in FastAPI and 404 in Flask.
- **Consistent errors:** `{"error": {"code", "message", ...}}`, no stack traces, and a request
  ID plus timing headers on every response.

## 8. Subscriptions

**Creating one:**
1. "Subscribe now" on a recommendation → `GET /api/subscriptions/draft`. Flask runs the
   engine in process and pre-fills quantity = `suggested_quantity` and frequency =
   `round(expected_purchase_interval)`. Without a recommendation it uses 1 pack every 7 days.
2. The customer edits it if they want (their values always win; the recommended values are
   stored for later analysis) and picks a delivery slot.
3. `POST /api/subscriptions`. The rules:
   - **messaging is required:** opt-in, a phone and a linked Telegram chat, otherwise 409
     `messaging_required`;
   - quantity 1–100, frequency 1–90 days;
   - the first delivery is at least 2 days out, on the customer's preferred weekday, and at
     most 180 days ahead;
   - one live subscription per customer and product (enforced in the database).
4. **Price:** subscriptions charge the subscriber price (`discount_price`), stored at
   subscription time. If it changes, the reminder says "price changed, was ₹X", and approving
   accepts the new price.
5. **₹1 subscription fee:** recorded once on the first approved order of an active
   subscription period. It is recorded, not collected.

**Managing it:** pause (optionally until a date; the scheduler resumes it) and resume, skip the
next delivery, change quantity/frequency/slot, cancel. Pausing, cancelling and skipping also
clear any pending reminder or hold.

**Statuses:**
- subscription: `ACTIVE`, `PAUSED`, `CANCELLED`;
- delivery occurrence: `SCHEDULED`, `STOCK_HOLD`, `NOTIFIED`, `DELAYED`, `APPROVED`,
  `ORDER_PLACED`, `SKIPPED` (user / no response / out of stock / operational),
  `OUT_OF_STOCK`, `CANCELLED`.

## 9. The delivery lifecycle (scheduler + approval)

The scheduler runs every 5 minutes inside Flask. A PostgreSQL advisory lock stops overlapping
runs, each row gets its own transaction (with SKIP LOCKED), and every date derives from a
`now` value, which makes demo time travel possible.

**Each run, in order:**
1. **Resume** paused subscriptions whose `paused_until` has been reached.
2. **Auto-skip** reminders not answered by the deadline → `SKIPPED / NO_RESPONSE`, notice
   sent, next cycle.
3. **Stock holds:** release holds the stock now covers (send the reminder), and expire holds
   past 18:00 → `OUT_OF_STOCK` notice, next cycle.
4. **Re-remind delayed** deliveries the day before their new date.
5. **Remind** deliveries due tomorrow, with one outcome each:
   - the customer can't be messaged → skipped, nothing charged;
   - **free stock** (on hand minus units promised to open reminders) is short →
     `STOCK_HOLD` until 18:00 the day before, with no message yet;
   - otherwise → `NOTIFIED`, reply by **21:00 IST** the day before (at least 60 minutes).

```
               reminder (day before)                 approve + slot
 SCHEDULED ───────────────────────► NOTIFIED ─────────────────────────► ORDER_PLACED
     │  stock short                  │   │  skip                           (order created,
     ▼                               │   └────────► SKIPPED (USER_SKIP)     stock decremented)
 STOCK_HOLD ── restocked ───────────►│   no reply by 21:00 → SKIPPED (NO_RESPONSE)
     │  not restocked by 18:00       │   delay 1–2 days → DELAYED ── re-reminded ──► NOTIFIED
     ▼                               │   stop → confirm → subscription CANCELLED
 OUT_OF_STOCK (customer told, next cycle, never charged)
```

**Approve** (from chat or the website), in one transaction:
1. `SELECT … FOR UPDATE` on the inventory row; check and decrement the stock and log an
   `ORDER` movement;
2. create the order `SUB-<occurrence>` (`source = subscription`, the chosen slot, IST
   timestamp) and the line `SUBI-<occurrence>`;
3. set the occurrence to `ORDER_PLACED` and advance the cycle.

If stock ran out in the meantime, the occurrence becomes `OUT_OF_STOCK` and nothing is
charged.

**Delay** (1 or 2 days, at most 2 in total, always before the next cycle) moves only this
delivery. The customer must **approve again**, and the regular cadence is unchanged.

**Two channels, one outcome:** every reminder appears in Telegram and in the website's
"Waiting for your reply" panel. Both call the same service functions. Whichever answers
first wins; the other gets 409 `delivery_finalised`, and the Telegram buttons are removed
after a website answer. A delivery can never be ordered twice.

## 10. Notifications (Telegram, designed for WhatsApp)

- **Why Telegram:** the product is designed for WhatsApp Business (Utility templates are drafted
  in `docs/WHATSAPP_TEMPLATES.md` and enforced in `sender.py`). Meta account restrictions
  blocked the test number, so the demo sends the same messages and buttons through a Telegram
  bot.
- **Linking:** the customer starts the bot and taps "Share my phone number". The number must be
  their own and match `customers.phone_e164`, and the chat is stored in `telegram_links`.
- **Messages:** reminder (Approve / Skip / Stop), slot picker, skip-or-delay choice, stop
  confirmation, confirmations, out-of-stock, auto-skipped, operational delay/skip, cancellation
  request. They are sent as the product photo with a caption, falling back to text.
- **Reliability:**
  - state is committed before sending, so a fast tap always finds its delivery;
  - incoming updates are deduplicated (`whatsapp_messages.wa_message_id`);
  - a failed send never undoes a business action;
  - Telegram keeps taps for 24 hours, so a bot that was offline catches up.

## 11. Autopay and payments (Razorpay, test mode)

1. `POST /api/payments/autopay/setup`: create (or reuse) a Razorpay customer and a recurring
   UPI order (₹1 authorisation, at most ₹5,000 per delivery, about 10-year validity). The
   mandate row is `PENDING`.
2. The browser opens Razorpay Checkout and the customer authorises the UPI mandate.
3. `POST /api/payments/autopay/setup/complete`: the server **verifies the HMAC signature**,
   fetches the payment, requires `captured` and a token, and marks the mandate `ACTIVE`.
4. `POST /api/payments/autopay/disable` requests Razorpay token cancellation
   (`cancellation_initiated` until the bank confirms).

Only `rzp_test_` keys are accepted, and live keys are rejected. One mandate covers all of a
customer's subscriptions. **Delivery charges are not executed:** the approval flow records the
order, and a future charge would still require that approval.

## 12. Admin panel (inventory and operations)

A separate Flask app and React site with **no login by design**. It is bound to 127.0.0.1, has a
Host-header check (blocks DNS rebinding) and requires JSON bodies on writes (blocks
cross-site form posts). It never imports customer auth.

| Page | What the admin can do |
|---|---|
| **At risk** | See held deliveries grouped by product (stock now, promised, shortfall, "customers are told at 6 PM") and restock with the shortfall pre-filled. A restock releases holds right away, oldest first, and the reminders go out. |
| **Inventory** | Stock per product vs open demand (`short` / `low` / `ok`), restock, adjust with a reason, movement history (`RESTOCK`, `ADJUST`, `ORDER`). |
| **Subscriptions** | Search by product, customer, name or phone (phones masked). **Delay** (1–2 days, customer must re-approve) or **skip** an unapproved delivery for operational reasons; the customer is told "Due to operational delays…". **Request cancellation:** the admin can't cancel; the customer confirms or declines in chat or on the website, the first answer wins, and the admin can withdraw. |

## 13. Limitations and next steps

- **Purchase history is synthetic.** Real customers start with no history and so no
  recommendations until they have orders.
- **Payments are simulated:** test-mode mandate only; delivery charges and the ₹1 fee are
  recorded, not collected.
- **Telegram stands in for WhatsApp;** the templates and sender interface are ready.
- **The admin panel has no login;** production needs role-based admin auth.
- **Not deployed:** everything runs on a developer machine, so the bot and scheduler stop
  when it sleeps (they catch up afterwards).
- **Database connection limit:** Supabase's session pooler allows 15 clients, shared by both
  developers. The recommendation API uses the transaction pooler, and each engine keeps 1
  idle connection.
- **Next:** use subscription feedback (skips, delays, edits) to suggest better
  quantities/frequencies; WhatsApp Cloud API; deployment; admin login; real payment capture
  after approval.

## 14. Where to find details

| Topic | Document / code |
|---|---|
| Setup, running, configuration | `README.md` |
| Data pipeline, schema, shared-database rules | `docs/DATA_PIPELINE.md` |
| Recommendation engine, API, auth reference | `docs/RECOMMENDATION_ENGINE.md` |
| Subscriptions, scheduler, Autopay, decision log | `docs/SUBSCRIPTIONS_CONTEXT.md` |
| Admin panel | `docs/ADMIN_PANEL_CONTEXT.md`, `admin-frontend/README.md` |
| Every customer message | `docs/WHATSAPP_TEMPLATES.md` |
| Engine code / tuning | `recommendation_engine/`, `recommendation_engine/config/scoring_config.json` |
| Scheduler | `app/subscriptions/jobs.py` |
| Approve, skip, delay, cancel rules | `app/subscriptions/service.py`, `app/constants.py` |

---

## Appendix A: End-to-end data flow (one customer, one product)

1. **History:** CUST-0001 bought milk every ~2 days (manual orders in `orders`/`order_items`).
2. **Sign-in:** phone OTP via MSG91 → FastAPI issues a JWT.
3. **Recommend:** `GET /api/v1/recommendations/me` → the engine reads history, scores milk
   "Due" with 2 packs every 2 days → shown at the top of the grid.
4. **Subscribe:** "Subscribe now" → Flask draft (engine in process) → the customer confirms →
   `subscriptions` row (ACTIVE, subscriber price stored) → the recommendation cache is
   cleared, so milk leaves the grid.
5. **Remind:** the scheduler, the day before delivery, checks free stock → `NOTIFIED` →
   Telegram reminder with the photo and Approve/Skip/Stop, also on the website.
6. **Approve:** the customer taps Approve, then picks 07:00–09:00 → one transaction: lock the
   inventory, decrement it, insert `SUB-<id>` order + line, `ORDER_PLACED`, next cycle.
7. **History:** the order appears in Order history (`source = subscription`) but is **not**
   used by the engine, so there is no feedback loop.
8. **Exceptions:** no reply → auto-skip at 21:00; short stock → hold → admin restocks →
   reminder; not restocked → out-of-stock notice; never charged in either case.

## Appendix B: Likely questions, short answers

- **Why not just auto-deliver?** Every charge must be approved; unwanted deliveries are the
  main reason subscriptions get cancelled.
- **Why two backends?** A clear ownership split (two developers) and a fast, read-only
  recommendation service; the shared token makes it one product for the customer.
- **Why exclude subscription orders from the engine?** Otherwise a subscription would
  reinforce its own frequency, a feedback loop.
- **Why a weighted median?** It's robust to one-off gaps (holidays) and recent behaviour counts
  more.
- **How do you stop abandoned products ranking as "Overdue"?** The lapse factor demotes a
  product once the gap exceeds twice its normal interval.
- **What if two people/channels answer the same reminder?** Row locks plus status checks:
  the first answer wins, and the other gets "no longer waiting for your reply".
- **What if stock runs out after the reminder?** Approval re-checks stock under a row lock, so
  nothing is charged and the customer is told.
- **How is double-scheduling prevented?** An advisory lock per scheduler run, SKIP LOCKED per
  row and `UNIQUE(subscription_id, scheduled_date)`.
- **How is the customer's identity protected?** Server-side OTP verification, short-lived
  tokens, rotating hashed refresh tokens with reuse detection, rate limits and IDs taken only
  from the token.
- **How do you test without touching real data?** Database tests use a local test database
  and a throwaway schema per test; they refuse to run against the shared database.
- **How did you demo time-dependent behaviour?** `POST /api/dev/run-scheduler?now=<time>`
  runs the real scheduler at a simulated time (only with `DEV_ENDPOINTS=1`).

## Appendix C: Suggested presentation outline (about 12 slides)

1. Title: Smart Reorder & Subscription Shopping
2. The problem: forgotten reorders and rigid subscriptions (§1)
3. Our solution: learn, recommend, subscribe, approve (§2)
4. System architecture (§3 diagram)
5. Tech stack (§4)
6. Data: catalogue, synthetic history, schema (§5)
7. Recommendation engine: scores and formula (§6)
8. Secure phone sign-in (§7)
9. Subscriptions and pricing (§8)
10. Delivery lifecycle: reminder → approve → order, with the state diagram (§9)
11. Notifications, Autopay, admin panel (§10–12)
12. End-to-end walkthrough (Appendix A), limitations and next steps (§13)
