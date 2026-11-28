"""Values shared by the subscription module (API, scheduler, WhatsApp flows, seed data)."""

from decimal import Decimal

# Business timezone. Dates shown to customers ("today", delivery dates) and the naive
# orders.order_datetime are in this zone; timestamptz columns store UTC.
TIMEZONE = "Asia/Kolkata"

# Delivery slots offered in the WhatsApp slot picker and stored in
# orders.delivery_slot / delivery_occurrences.delivery_slot / subscriptions.preferred_slot.
DELIVERY_SLOTS = ("07:00-09:00", "09:00-12:00", "12:00-15:00", "15:00-18:00", "18:00-21:00")

# Subscription limits.
QUANTITY_MIN, QUANTITY_MAX = 1, 100
FREQUENCY_DAYS_MIN, FREQUENCY_DAYS_MAX = 1, 90

# Used when there is no recommendation for the customer + product.
DEFAULT_QUANTITY = 1
DEFAULT_FREQUENCY_DAYS = 7
SUBSCRIPTION_FEE_AMOUNT = Decimal("1.00")

# Razorpay test-mode mandate enrollment. Revisit these values before enabling live payments.
RAZORPAY_AUTOPAY_AUTHORIZATION_AMOUNT_PAISE = 100
RAZORPAY_AUTOPAY_MAX_AMOUNT_PAISE = 500_000
RAZORPAY_AUTOPAY_VALIDITY_DAYS = 3652

# A delivery can be scheduled no sooner than this many days from today (leaves room for
# the ~24h WhatsApp reminder) and no later than MAX_SCHEDULE_AHEAD_DAYS.
MIN_LEAD_DAYS = 2
MAX_SCHEDULE_AHEAD_DAYS = 180

# Scheduler.
# Reminders go out once the delivery date is at most this many days away (i.e. the day before).
REMINDER_DAYS_BEFORE = 1
# Customers must reply by this local time on the day before delivery...
RESPONSE_DEADLINE_LOCAL_TIME = "21:00"
# ...but always get at least this long to reply (late reminders, demo time travel).
MIN_RESPONSE_WINDOW_MINUTES = 60
# A delivery that is short of stock at reminder time is held (STOCK_HOLD, no message) until
# this local time on the day before delivery, so the admin can restock. Restocking sends the
# normal reminder; a hold still unresolved at this time becomes OUT_OF_STOCK and the customer
# is told. 18:00 leaves 3 hours to reply before RESPONSE_DEADLINE_LOCAL_TIME.
STOCK_HOLD_UNTIL_LOCAL_TIME = "18:00"

# Admin panel inventory status: "low" when stock left after open reminders and held deliveries
# (on hand - needed) is below this; "short" when it's below zero (some holds can't be released).
LOW_STOCK_BUFFER = 5
SCHEDULER_INTERVAL_MINUTES = 5

# "Delay" choices offered in WhatsApp after Skip. A delay moves this delivery only; the
# customer is reminded again before the new date and must approve again (every charge is
# approved). The total delay must stay below the subscription frequency so it can't run
# into the next cycle.
DELAY_OPTIONS_DAYS = (1, 2)
MAX_TOTAL_DELAY_DAYS = 2
