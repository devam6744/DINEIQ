# DineIQ — Master Blueprint v2 (Single Source of Truth)

**Read this first.** This document fully specifies DineIQ. It replaces the earlier "Core System" PDF wherever the two differ. Business rules carry IDs (`BR-xx`) and critical tests carry IDs (`T-xx`); plans, code, tests and reports refer to them by ID. If something is unclear or contradictory, ask the project owner. Do not guess.

**Contents:** 1 Identity · 2 Scope · 3 Stack and setup · 4 Roles · 5 Data model · 6 State machines · 7 Business rules · 8 End-to-end flows · 9 Routes · 10 Polling and alerts · 11 Security · 12 Edge cases · 13 UI · 14 SDLC phases · 15 Tests · 16 Run and demo · 17 Changes from v1 · 18 Known limitations

---

## 1. Project identity

**DineIQ — AI-Driven Digital Dining System.** A QR-based restaurant ordering system. Customers log in with OTP, choose dine-in or takeaway, browse an AI-assisted menu, order, track, and pay. Kitchen and waiter staff work from notification-driven panels.

**Context:** college System Analysis and Design project. It must run reliably on a laptop for a live demo, and the student must be able to explain every part in a viva. Prefer simple, readable code over clever code.

**Design philosophy (governs every decision):** the system calculates, tracks and communicates. Physical actions (handing over money, serving or handing over food) are always done by a human.

## 2. Scope

**In scope:** compulsory OTP login, dine-in and takeaway, table QR and takeaway QR, multi-language menu, AI assistant, recommendations, cart and orders with cooking notes, kitchen panel, waiter/counter panel, waiter-assisted ordering, waiter verification of a new dine-in table, reorder from history, billing with GST, cash and online payment, loyalty points, PDF invoice, feedback, complaints, "Call Waiter", admin management, analytics, bestseller tags, day-end report.

**Out of scope (do not build):** inventory, raw materials, recipes, suppliers, purchase orders, guest checkout, in-app refunds, delivery, multiple restaurants/branches.

## 3. Stack and setup

### 3.1 Fixed stack
- Python 3.11+ (3.12 recommended), Django 5.2 LTS (`Django>=5.2,<5.3`)
- Server-rendered Django templates with plain HTML, CSS and JavaScript. No frontend framework, no CSS framework.
- SQLite. No Redis, Celery, Docker or WebSockets.
- Polling every 8–10 s plus sound, badge and (where supported) browser notification.
- WeasyPrint (PDF), Pillow (images), qrcode (QR PNGs), python-dotenv, whitenoise (static files), Chart.js (vendored in `static/`, no CDN needed at demo time)
- Payment: `mock` provider (default) or Razorpay test mode
- AI: keyword search always; optional free-tier LLM
- Pin exact versions in `requirements.txt` after the first successful install.

### 3.2 Project structure
```
config/            settings, urls
accounts/          StaffUser, Customer, OTP, role decorators
tables/            Table, TableSession, session services, QR generation
menu/              Category, MenuItem, translations, tags, AI assistant
orders/            Order, OrderItem, Bill, Feedback
  services/        ordering.py, billing.py, payments.py, loyalty.py, expiry.py
complaints/        ComplaintCategory, Complaint
recommendations/   ItemCombination
dashboard/         analytics, day-end report (no models)
templates/  static/  tests/  docs/
```
Views stay thin. Every state change and money calculation lives in a service function.

### 3.3 Configuration (`.env`, with a committed `.env.example`)
```
SECRET_KEY=
DEBUG=True
ALLOWED_HOSTS=127.0.0.1,localhost
SITE_URL=http://127.0.0.1:8000
OTP_MODE=console
PAYMENT_PROVIDER=mock
RAZORPAY_KEY_ID=
RAZORPAY_KEY_SECRET=
RAZORPAY_WEBHOOK_SECRET=
LLM_ENABLED=False
LLM_API_KEY=
LLM_MODEL=
```

### 3.4 Required settings
- `TIME_ZONE="Asia/Kolkata"`, `USE_TZ=True`
- SQLite options: `{"timeout": 20, "transaction_mode": "IMMEDIATE", "init_command": "PRAGMA journal_mode=WAL;"}`
- `AUTH_USER_MODEL="accounts.StaffUser"` set **before the first migration**
- Database cache backend (`createcachetable`) for OTP and rate limits
- Languages: `en` (mandatory) and `hi` by default; more can be added in settings

## 4. Roles and permissions

| Action | Customer (owner) | Customer (member) | Kitchen | Waiter | Admin |
|---|---|---|---|---|---|
| Browse, add to cart, order | Yes | Yes | No | Assisted order | No |
| Cancel a not-yet-accepted order | Any in session | Own | No | No | No |
| Request bill, redeem points, pay | Yes | No | No | Assisted bill only (no redeem) | Assisted bill only (no redeem) |
| Accept / reject / prepare / ready | No | No | Yes | No | Yes |
| Toggle item availability | No | No | Yes | No | Yes |
| Mark served or picked up, mark cash paid | No | No | No | Yes | Yes |
| Acknowledge / resolve complaint | No | No | No | Yes | Yes |
| Force-close a session | No | No | No | Yes | Yes |
| Verify or reject a new dine-in table | No | No | No | Yes | Yes |
| Reorder from own history | Yes | Yes | No | No | No |
| Menu, staff, tables, analytics | No | No | No | No | Yes |

The **owner** is the customer who opened the session. A **member** joined with the table code.

## 5. Data model

Money is always `DecimalField` (never float). All status fields use `TextChoices` plus a DB `CheckConstraint`. Every FK states `on_delete`.

### 5.1 accounts
- **StaffUser**(AbstractUser): `role` (admin, waiter, kitchen), required. Only Admin creates staff and resets passwords. Deactivate, never delete.
- **Customer**: `phone_number` (10 digits, normalised, unique), `name` (max 80), `loyalty_points` (PositiveInteger, default 0), `created_at`. Not a Django auth user.

### 5.2 tables
- **Table**: `id` UUID PK, `table_number` (unique), `is_active_session` (bool; a cached value written only by the session service — TableSession is the truth).
- **TableSession**: `id` UUID PK; `table` FK PROTECT **nullable (null = takeaway)**; `customer` FK PROTECT **required** (owner); `session_token` UUID unique; `join_code` (4 digits, dine-in only); `status` (active, bill_requested, paid, closed); `started_at`; `ended_at` null; `closed_by` FK StaffUser null SET_NULL; `close_reason` blank; `verified_by` FK StaffUser null PROTECT (dine-in only; null = not yet verified).
  - Constraint: one open (active or bill_requested) session per table.
  - Constraint: one open session per customer (owner).

### 5.3 menu
- **Category**: `name` unique.
- **MenuItem**: `category` FK PROTECT; `price` (8,2) > 0; `is_available`; `image` (optional, max 2 MB); `food_type` (veg, non_veg, egg).
- **MenuItemTranslation**: `menu_item` FK CASCADE; `language_code`; `name`; `description`. Unique (menu_item, language_code). An `en` row is mandatory and is the fallback.
- **Tag**: `name`; `section` FK Category CASCADE. Unique (name, section).
- **MenuItemTag**: `menu_item`, `tag` (both CASCADE), unique pair; tag.section must equal the item's category.

### 5.4 orders
- **Order**: `session` FK PROTECT; `placed_by` FK Customer PROTECT; `placed_by_staff` FK StaffUser null SET_NULL; `order_type` (dine_in, takeaway); `client_request_id` UUID **unique**; `status` (awaiting_kitchen, accepted, preparing, ready, served, cancelled); `cancel_reason` blank; `cancelled_by` (kitchen, customer, staff, system, blank); `accepted_by`, `served_by` FK StaffUser null SET_NULL; `created_at`, `accepted_at`, `ready_at`, `served_at`.
- **OrderItem**: `order` FK CASCADE; `menu_item` FK PROTECT; `quantity` 1–20; `price_at_order` (8,2); `note` (max 200); `is_cancelled`; `cancel_reason` blank.
- **Bill**: `session` OneToOne PROTECT; `invoice_number` unique (`DIQ-000123`, assigned in the creating transaction); `subtotal`, `cgst_percent` 2.5, `sgst_percent` 2.5, `cgst_amount`, `sgst_amount`, `discount_amount` 0, `total_amount` (all Decimal 10,2); `points_redeemed` 0; `points_earned` 0; `payment_method` (cash, online, blank); `payment_status` (pending, paid); `marked_paid_by` null; `gateway_order_id` blank; `gateway_payment_id` null unique; `needs_attention` False; `attention_note` blank; `generated_at`; `paid_at` null.
- **Feedback**: `session` FK; `order_item` **OneToOne**; `rating` 1–5; `comment` (max 500); `created_at`.

### 5.5 complaints and recommendations
- **ComplaintCategory**: `name` unique; `is_service_request` (True only for "Call Waiter"). Seed: Food Quality, Service, Billing, Cleanliness, Other, Call Waiter.
- **Complaint**: `session` FK; `category` FK PROTECT; `description` (max 500); `status` (open, acknowledged, resolved); `raised_at`; `acknowledged_by/at`; `resolved_by/at`; `resolution_note`.
- **ItemCombination**: `item_a`, `item_b` FK CASCADE; `count`. Unique pair; CheckConstraint `item_a_id < item_b_id`.

### 5.6 ER diagram
```mermaid
erDiagram
    CUSTOMER ||--o{ TABLESESSION : owns
    CUSTOMER ||--o{ ORDER : places
    TABLE |o--o{ TABLESESSION : hosts
    TABLESESSION ||--o{ ORDER : contains
    TABLESESSION ||--o| BILL : generates
    TABLESESSION ||--o{ FEEDBACK : receives
    TABLESESSION ||--o{ COMPLAINT : raises
    ORDER ||--|{ ORDERITEM : includes
    ORDERITEM ||--o| FEEDBACK : rated_by
    CATEGORY ||--o{ MENUITEM : groups
    CATEGORY ||--o{ TAG : scopes
    MENUITEM ||--o{ ORDERITEM : ordered_as
    MENUITEM ||--o{ MENUITEMTRANSLATION : has
    MENUITEM ||--o{ MENUITEMTAG : tagged_with
    TAG ||--o{ MENUITEMTAG : applied_as
    MENUITEM ||--o{ ITEMCOMBINATION : item_a
    MENUITEM ||--o{ ITEMCOMBINATION : item_b
    COMPLAINTCATEGORY ||--o{ COMPLAINT : classifies
    STAFFUSER |o--o{ ORDER : accepts_serves
    STAFFUSER |o--o{ BILL : marks_paid
    STAFFUSER |o--o{ TABLESESSION : verifies
    STAFFUSER |o--o{ COMPLAINT : handles
```

## 6. State machines

**Implementation rule for every transition:** do a conditional update — `Model.objects.filter(pk=x, status=expected).update(status=new, ...)`. If it returns 0, someone else changed it: return HTTP 409 and refresh. Do not rely on `select_for_update()`; SQLite ignores it.

### 6.1 Order
```mermaid
stateDiagram-v2
    [*] --> awaiting_kitchen
    awaiting_kitchen --> accepted : kitchen accepts
    awaiting_kitchen --> cancelled : reject, customer cancel, or staff close
    accepted --> preparing : kitchen starts
    accepted --> cancelled : kitchen, staff close, or expiry
    preparing --> ready : kitchen
    preparing --> cancelled : kitchen or staff close
    ready --> cancelled : staff close
    ready --> served : waiter serves or hands over
    served --> [*]
    cancelled --> [*]
```
Exceptions: a takeaway-session order (`session.table is None`) cannot go to `preparing` until its bill is paid, and cannot be cancelled after payment.

### 6.2 TableSession
```mermaid
stateDiagram-v2
    [*] --> active : OTP verified
    active --> bill_requested : owner requests bill
    bill_requested --> active : request cancelled or an item cancelled
    bill_requested --> paid : payment confirmed
    active --> closed : staff close or expiry
    bill_requested --> closed : staff close or expiry
    paid --> [*]
    closed --> [*]
```

### 6.3 Bill and Complaint
- Bill: `pending → paid`, exactly once. No other transition.
- Complaint: `open → acknowledged → resolved`. Admin may resolve directly from `open`.

## 7. Business rules

### Login and session
- **BR-01** Login is compulsory. Only the landing and login pages work without a verified customer. There is no guest mode.
- **BR-02** OTP: 6 random digits, stored hashed, expires in 5 min, max 3 wrong attempts, resend after 30 s, max 5 sends per hour per phone. `OTP_MODE=console` prints it in the server terminal. Never return an OTP in a response. (Temporary `OTP_MODE=demo` fixed code `123456` is allowed strictly when `DEBUG=True` for local testing and is disabled in production.)
- **BR-03** Customer login lasts 30 days; staff login 12 hours. Rotate the session key on login.
- **BR-04** A first-time customer must enter a name before continuing.
- **BR-05** A TableSession is created only after verified login, never on QR scan alone.
- **BR-06** Dine-in: if the table has no open session, create one, make this customer the owner, and show the 4-digit join code (owner and staff only).
- **BR-07** If the table has an open session and this customer is not its owner, ask for the join code. 5 wrong tries lock that customer out for 10 min. A correct code makes them a member. The owner is never overwritten.
- **BR-08** Owner-only actions: request bill, redeem points, pay, earn points. Members can order, cancel their own waiting orders, track, complain, and rate their own items.
- **BR-09** An owner who logs in on another phone gets the same open session. A member re-enters the code.
- **BR-10** Staff can force-close an unpaid open session with a mandatory reason; all unserved orders become cancelled. A session with no non-cancelled order for 30 min closes automatically. If a customer with an open session scans another table or starts a new takeaway: close the old one if it has no orders; otherwise keep it and say what to do (use the parcel option, pay or cancel the takeaway, or ask staff).

### Table verification
- **BR-50** A dine-in session starts unverified. Its orders stay hidden from the kitchen, and kitchen APIs refuse them (409), until a waiter verifies the table. The waiter walks to the table, matches the join code on the customer's phone with the code on the waiter panel, then taps **Verify**. This happens once per session; later orders go straight to the kitchen. The customer sees "Waiting for waiter to confirm your table". Takeaway sessions need no verification (prepayment protects them). A waiter-assisted session is verified by that waiter automatically.
- **BR-51** If nobody is at the table or the code does not match, the waiter taps **Reject** with a reason: the session closes and its orders are cancelled (`cancelled_by=staff`). Waiting verifications sit at the top of the waiter queue and turn urgent after 3 min. They are never auto-approved.

### Menu and ordering
- **BR-11** The server is the only source of price and availability. The client sends only item IDs, quantities, notes, order type and `client_request_id`.
- **BR-12** If any cart item is unavailable, reject the whole order, name the items, and keep the rest of the cart.
- **BR-13** Repeating a `client_request_id` returns the existing order. It never creates a second one. A request ID belonging to another session is rejected.
- **BR-14** Quantity 1–20 per line, at most 30 lines, note up to 200 characters.
- **BR-15** New orders are accepted only while the session is `active`.
- **BR-16** Customers cancel only `awaiting_kitchen` orders: the owner any order in the session, a member only their own.
- **BR-17** Kitchen rejection and item cancellation need a reason. If all items are cancelled, the order is cancelled.
- **BR-18** Kitchen and Admin can mark items out of stock.
- **BR-19** When an order is accepted (once), increment ItemCombination for each unique item pair, smaller ID first, using `F()`.
- **BR-20** Recommendations: top 3 available items not already in the cart.
- **BR-52** **Reorder:** on a past order in history, the customer's own non-cancelled items and notes are copied into the cart for the current open session, at current price and availability. Unavailable items are skipped and named. It never places the order by itself. With no open session, ask them to scan a table QR or choose takeaway first.

### Dine-in and takeaway
- **BR-21** A takeaway session has `table = null`; all its orders are `takeaway`.
- **BR-22** A dine-in session may mark an order as `takeaway` (parcel). Same bill, no prepayment.
- **BR-23** Takeaway session flow: place → accept → **pay** → preparing → ready → picked up. "Start preparing" stays locked until paid.
- **BR-24** A takeaway session still unpaid 15 min after its first accepted order is expired: orders cancelled by the system, session closed.
- **BR-25** After payment, a takeaway order cannot be cancelled in the app. Admin handles exceptions offline and notes them on the bill.
- **BR-26** The order ID is the takeaway token number.

### Billing, payment, loyalty
- **BR-27** Bill request (owner only, except waiter-assisted sessions under BR-44 where Waiter/Admin may request/generate the bill with `redeem_points=False`). Dine-in: at least one non-cancelled order and every order `served` or `cancelled`. Takeaway: at least one `accepted` order and none `awaiting_kitchen`.
- **BR-28** Subtotal = Σ(price_at_order × quantity) over non-cancelled items in non-cancelled orders.
- **BR-29** `discount` = 50 if the owner redeems (points ≥ 100 and subtotal ≥ 50), else 0. `taxable = subtotal − discount`; `cgst = taxable × 2.5%`; `sgst = taxable × 2.5%`; `total = taxable + cgst + sgst`. Use Decimal and `ROUND_HALF_UP` to 2 places.
- **BR-30** Redeemed points are deducted only when the bill becomes paid. Only the OTP-verified owner's own request can redeem.
- **BR-31** The owner can cancel a bill request while unpaid; the session returns to `active`. Any item or order cancellation during `bill_requested` does the same. Re-requesting recalculates the same bill, keeps its invoice number and clears `gateway_order_id`.
- **BR-32** Cash: only waiter or admin can "Mark Paid"; record `marked_paid_by`.
- **BR-33** Online: the server creates the gateway order for exactly `total` (in paise); verifies the signature on both checkout callback and webhook; checks order ID and amount.
- **BR-34** Every `pending → paid` goes through one function, `settle_bill()`, in one transaction, only if the session is `bill_requested`: conditional update of the bill; deduct redeemed points (conditional, points ≥ 100); `points_earned = int(total // 10)` credited with `F()`; session → `paid`; free the table. No `post_save` signals for money.
- **BR-35** Failed or abandoned payment leaves the bill `pending`; the customer can retry or switch to cash.
- **BR-36** A payment for an already-paid bill, a session that is not `bill_requested`, a stale gateway order or a wrong amount changes no balances. Set `needs_attention` with a note and show it on the admin dashboard.
- **BR-37** Invoice PDF only for paid bills, only for the owner or staff. One function serves download and staff print. If WeasyPrint cannot load, serve a print-friendly HTML invoice.
- **BR-38** Order history shows the customer's own sessions and orders.

### Feedback, complaints, service requests
- **BR-39** Rating only for non-cancelled items of `served` orders, once per item (owner: any item in the session; member: own items). Prompt appears as soon as the order is served and stays available from history.
- **BR-40** Participants can raise a complaint while the session is open, or while a paid takeaway still has an unserved order.
- **BR-41** "Call Waiter" is a service request: description optional, one open request per session, excluded from complaint analytics.
- **BR-42** All waiters see all complaints and requests (there is no table assignment).
- **BR-43** Waiter acknowledges; waiter or admin resolves (note required for complaints, optional for service requests). Customer sees status changes live.

### Waiter-assisted orders
- **BR-44** For a customer without a working phone or OTP, a waiter enters phone and name, opens the session and places the order (`placed_by_staff` set). No points redemption; points are still earned. Waiter or Admin may request/generate the bill for a waiter-assisted session (with `redeem_points=False` enforced) so it can be settled via cash.

### AI assistant
- **BR-45** Keyword search over names, descriptions and tags always works.
- **BR-46** Optional LLM layer: 5 s timeout, fall back to keywords on any error. It returns item IDs from the supplied list only; the server drops unknown or unavailable IDs. Send no personal data. Render any text as plain text. Limit 10 queries per minute per customer.

### Analytics
- **BR-47** Revenue counts paid bills only. Item sales count non-cancelled items in paid sessions.
- **BR-48** Bestseller refresh (command and admin button): top 5 per category over 30 days; replaces old Bestseller tags.
- **BR-49** Day-end report: cash and online totals, cash by staff member, cancellations with reasons, unpaid closed sessions, bills needing attention.

## 8. End-to-end flows

### 8.1 Dine-in
1. Scan table QR (`/menu/<table_uuid>/`) → login with OTP if needed → name on first visit.
2. Choose **Dine-in (Table N)** or **Takeaway**.
3. Dine-in: open or join the table session (BR-06, BR-07).
4. Pick language → browse or ask the AI assistant → add items with notes → see recommendations → optionally tick "Pack this order" → Place Order.
5. First order of a dine-in session: waiter verifies the table (BR-50). Then kitchen accepts → preparing → ready. Waiter is alerted, serves, marks served.
6. Customer rates items; may order again, complain or call the waiter.
7. Owner requests bill → optionally redeems points → cash or online.
8. Paid → points credited → session closed → table free → PDF available.

### 8.2 Takeaway
1. Scan counter QR (`/takeaway/`) or choose Takeaway after a table scan → login.
2. Order → kitchen accepts → customer sees **Pay now**.
3. Online, or cash at the counter (waiter marks paid).
4. Kitchen unlocks "Start preparing" → ready → customer is alerted with token number.
5. Counter staff hands over → marks "Picked up" (status `served`) → rating prompt.

The tracking page must keep working after payment: it authorises by customer, not by open session. The kitchen queue filters by **order** status, so paid takeaway orders stay visible.

### 8.3 Kitchen
New orders (oldest first) → Accept or Reject (reason) → Start preparing → Ready. Each card shows a large badge (`DINE-IN · Table 5`, `DINE-IN · Table 5 · PARCEL`, or `TAKEAWAY · #42 · PACK`), items, quantities, **cooking notes highlighted**, age timer and paid state for takeaway. The kitchen can cancel a single item or mark a menu item out of stock.

### 8.4 Waiter / counter
One action queue: **new tables to verify** (table number, customer name, join code), ready to serve or hand over, service requests, complaints, cash to collect. Also: assisted order, force-close session, print bill.

### 8.5 Admin
Django admin for CRUD (staff, tables, categories, items, translations, tags, complaint categories) with inlines and search. Custom `/dashboard/`: sales by date range, top and worst items, complaints by category and date, bills needing attention, day-end report, bestseller refresh, QR downloads.

## 9. Routes

| Route | Method | Who | Purpose |
|---|---|---|---|
| `/menu/<table_uuid>/` | GET | public → login | Table entry |
| `/takeaway/` | GET | public → login | Takeaway entry |
| `/login/`, `/login/verify/`, `/login/name/` | GET, POST | public | OTP login |
| `/session/start/`, `/session/join/` | POST | customer | Choose type, join by code |
| `/menu/` | GET | participant | Menu and cart |
| `/api/assistant/`, `/api/recommendations/` | POST, GET | participant | Suggestions |
| `/api/orders/` | POST | participant | Place order |
| `/api/orders/<id>/cancel/` | POST | BR-16 | Cancel |
| `/api/sessions/<id>/status/` | GET | participant | Polling |
| `/api/bill/request/`, `/api/bill/cancel/`, `/api/bill/pay/` | POST | owner (or waiter/admin for assisted bill request) | Billing |
| `/api/payments/verify/` | POST | owner | Checkout callback |
| `/api/payments/webhook/` | POST | gateway (signature, CSRF-exempt) | `order.paid` |
| `/api/feedback/`, `/api/complaints/` | POST | participant | Feedback, complaint, call waiter |
| `/orders/history/`, `/bills/<id>/pdf/` | GET | customer / staff per BR-37 | History, invoice |
| `/api/orders/<id>/reorder/` | GET | customer, own order only | Items to add to cart (BR-52) |
| `/api/waiter/sessions/<id>/{verify,reject,bill}/` | POST | waiter, admin | Table verification & assisted bill |
| `/staff/login/`, `/staff/logout/` | GET, POST | staff | Staff auth |
| `/kitchen/`, `/api/kitchen/orders/` | GET | kitchen, admin | Panel and feed |
| `/api/kitchen/orders/<id>/{accept,reject,preparing,ready}/` | POST | kitchen, admin | Transitions |
| `/api/kitchen/items/<id>/cancel/`, `/api/kitchen/menu/<id>/availability/` | POST | kitchen, admin | Item actions |
| `/waiter/`, `/api/waiter/feed/`, `/waiter/assist/` | GET, POST | waiter, admin | Panel, feed, assisted order |
| `/api/waiter/orders/<id>/served/`, `/api/waiter/bills/<id>/mark-paid/`, `/api/waiter/sessions/<id>/close/`, `/api/waiter/complaints/<id>/{acknowledge,resolve}/` | POST | waiter, admin | Actions |
| `/dashboard/...` | GET, POST | admin | Analytics |
| `/admin/` | — | admin | Django admin |

**JSON shape:** `{"ok": true, "data": {...}}` or `{"ok": false, "error": {"code": "ITEM_UNAVAILABLE", "message": "..."}}`. Status: 400 invalid, 401 not logged in, 403 wrong role, 404 missing or not yours, 409 state conflict, 429 rate limited.

## 10. Polling and alerts
- Kitchen, waiter, and customer status feeds poll every 2.5 s (2–3 s) with a 4.5 s request timeout and `setTimeout` after the previous request finishes, so requests never overlap.
- All three panels trigger an immediate refresh on `visibilitychange` (tab wake-up), `online` reconnect, and manual Refresh/Sync tap.
- A new unverified table order alerts the waiter; the kitchen is alerted only after verification.
- The client remembers seen event keys (for example `order:42:ready`) and alerts only for new ones. No alert flood on first load.
- Alert = sound + on-screen badge + tab title. Staff press **Enable alerts** once (browsers block sound without a tap).
- Browser notifications are a bonus: they need HTTPS or localhost, and on Android Chrome must go through a service worker (`registration.showNotification`). Never depend on them.
- Customer polling pauses when the tab is hidden and resumes immediately on focus. Staff polling continues (browsers may slow it).
- After 2 failed polls show "Connection lost, retrying" and keep the last data; on `401`/`403` stop retrying and prompt sign-in.

## 11. Security checklist
- Role-scoped session cookies (`sessionid` for Customer; `dineiq_kitchen_sid`, `dineiq_waiter_sid`, `dineiq_admin_sid` for Staff) keep Customer, Kitchen, Waiter, and Admin isolated even when demoed in separate tabs of the same browser, without clobbering cross-tab CSRF tokens.
- CSRF token on every POST from JavaScript; only the webhook is exempt and it verifies the signature.
- Every object lookup is scoped to the caller (participant, owner or role). Someone else's object returns 404.
- Role decorator on every staff page **and** API.
- Never insert user text (notes, names, complaints, reasons, AI text) with `innerHTML`; use `textContent`.
- Explicit field allow-lists in forms and request parsing. Never accept price, total, status or points from the client.
- Cookies: HttpOnly, SameSite=Lax, Secure on HTTPS.
- Rate limits: OTP, join code, assistant, complaints.
- Secrets only in `.env` (git-ignored). Never log OTPs (except console mode), keys or full phone numbers.
- Any public or tunnel URL runs with `DEBUG=False`.

## 12. Edge cases (expected behaviour)

| Situation | Result |
|---|---|
| Double tap on Place Order | One order |
| Two kitchen users accept together | One succeeds, the other gets 409 and refreshes |
| Item goes out of stock while in cart | Order rejected with item names |
| Second phone at an occupied table | Join code required |
| Customer closes browser mid-meal | Logging in again restores the session |
| Item cancelled while bill is requested | Session back to `active`; request bill again |
| Every order rejected | No bill possible; reorder, or session expires |
| Customer leaves without paying | Staff force-close; shows in day-end report |
| Webhook delivered twice | Second is a no-op |
| QR photo used to order from outside | Waiter finds no matching customer and rejects; kitchen never sees it |
| Fake session opened on a table with real guests | Guests are asked for a code they lack, call staff; waiter rejects it and they start again |
| Paid online after cash already recorded | `needs_attention` flag, no double points |
| Payment fails | Bill stays pending, points untouched |
| Takeaway never paid | Cancelled after 15 min |
| Missing Hindi translation | English shown |
| LLM down or quota over | Keyword results |

Time-based expiry (BR-10, BR-24) runs from one `expire_stale()` service, called by the staff feeds, entry pages and a management command.

## 13. UI and UX
- Before building screens, write a short design plan (colour tokens, type, layout) and get approval. Avoid a generic template look.
- Suggested tokens (CSS variables, one file): leaf `#1F6F4A` (primary), turmeric `#E3A21A` (takeaway/pack), chilli `#B3261E` (alerts, non-veg), steel `#F3F5F4` (surface), ink `#17201C` (text). Fonts self-hosted, with Devanagari support (for example Mukta).
- Customer: mobile-first (360 px), sticky cart bar, photo cards with veg/non-veg mark, order status timeline, tap targets at least 44 px.
- Kitchen: large cards readable from a distance, landscape. Badges use words as well as colour.
- Waiter: phone-friendly action queue, most urgent first.
- Every screen has loading, empty and error states. Errors say what happened and what to do next.

## 14. SDLC: phases and exit criteria

Work one phase at a time. Each phase: **plan → project owner approves → write tests for its rules → implement → run all tests → check in browser → report → commit → stop.**

| # | Phase | Done when |
|---|---|---|
| 0 | Setup: repo, venv, settings, `.env.example`, `docs/PROGRESS.md` | Server runs; `manage.py check` clean |
| 1 | All models, constraints, migrations, admin, `seed_demo` | Constraint tests pass; seed runs on an empty DB |
| 2 | Staff auth and roles; customer OTP | BR-01–04; T-01 |
| 3 | Table and takeaway QR, sessions, join code | BR-05–10, BR-21; T-02, T-17 |
| 4 | Menu, languages, cart, order placement, keyword assistant | BR-11–16, BR-22, BR-45; T-03, T-04 |
| 5 | Kitchen panel | BR-17–19, BR-23, BR-26; T-09, T-10, T-13 |
| 6 | Waiter panel, alerts, assisted order, table verification | BR-44, BR-50, BR-51; T-19, T-20; alerts verified by hand |
| 7 | Billing, mock then Razorpay test payment, loyalty, PDF | BR-24, BR-25, BR-27–38, BR-52; T-05–08, T-11, T-12, T-14, T-15, T-18, T-21 |
| 8 | Feedback, complaints, call waiter | BR-39–43 |
| 9 | Recommendations, analytics, bestseller, day-end | BR-20, BR-47–49; T-16 |
| 10 | Optional LLM layer | BR-46; works with LLM off |
| 11 | Hardening: security review, edge cases, README, demo rehearsal | Every row of sections 11 and 12 verified |

Git: initial commit on `main`, one branch per phase, small commits, merge only when green.

`seed_demo` creates: 1 admin, 1 waiter, 1 kitchen user (passwords printed once, demo only), 6 tables with QR PNGs, takeaway QR, 4 categories, about 20 items with en and hi names, tags, complaint categories.

## 15. Critical tests

Use Django `TestCase` against a real SQLite database. Mock only the gateway, the LLM and time.

| ID | Must prove |
|---|---|
| T-01 | OTP expiry, attempt limit, resend limit |
| T-02 | Second customer cannot enter a table without the code; owner unchanged |
| T-03 | A tampered client price is ignored |
| T-04 | Same `client_request_id` twice gives one order |
| T-05 | Cancelled orders and items are not billed |
| T-06 | 2 × ₹180 + 1 × ₹90: total 472.50, points 47. With redemption: taxable 400, total 420.00, points 42. Subtotal 333: total 349.66 |
| T-07 | `settle_bill` twice credits points once |
| T-08 | Bill request blocked while an order is preparing; ordering blocked after request |
| T-09 | Unpaid takeaway cannot start preparing |
| T-10 | Second accept returns 409 |
| T-11 | A member cannot request the bill or redeem |
| T-12 | Customer A gets 404 for customer B's order and invoice |
| T-13 | Waiter gets 403 on kitchen APIs |
| T-14 | Failed payment keeps points |
| T-15 | Unpaid takeaway expires after 15 min |
| T-16 | Call Waiter is not counted as a complaint |
| T-17 | Force close frees the table |
| T-18 | Bad payment signature is rejected |
| T-19 | Unverified dine-in order is absent from the kitchen feed and accept returns 409 |
| T-20 | Rejecting a table closes the session, cancels its orders and frees the table |
| T-21 | Reorder uses current price, skips unavailable items, and another customer gets 404 |

## 16. Run and demo

```
python -m venv venv
venv\Scripts\activate            # Linux/Mac: source venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createcachetable
python manage.py seed_demo
python manage.py runserver 0.0.0.0:8000
```
- **Phones on the same Wi-Fi:** set `SITE_URL=http://<laptop-IP>:8000`, add the IP to `ALLOWED_HOSTS`, regenerate QR codes.
- **WeasyPrint on Windows** needs extra system libraries (Pango). Follow its official install guide; the HTML fallback covers failures.
- **Razorpay webhooks** need a public HTTPS URL (tunnel). The signed checkout callback works without one; `PAYMENT_PROVIDER=mock` works offline.
- **`compilemessages`** needs GNU gettext installed.
- **Demo:** use separate browsers or private windows for customer, kitchen and waiter.

**Demo script:** scan table → OTP → order with a note → second phone joins by code → waiter verifies table → kitchen accepts → waiter serves → rate → call waiter → bill with points → pay → PDF → reorder from history → takeaway order with prepayment → admin dashboard.

The mock provider shows "Succeed" and "Fail" buttons and signs its payload, so it runs the same verification path as the real gateway. It is available only when `PAYMENT_PROVIDER=mock`.

## 17. Changes from v1 (update the diagrams)

**Schema**
- Order: `order_type`, `client_request_id`, `placed_by`, `placed_by_staff`, `cancelled_by`, `accepted_at`, `ready_at`, `served_at`
- TableSession: `table` optional, `customer` required, `join_code`, `closed` status, `ended_at`, `closed_by`, `close_reason`, `verified_by`
- OrderItem: `note`, `is_cancelled`, `cancel_reason`
- MenuItem: `image`, `food_type`
- Bill: `points_earned`, `gateway_order_id`, `gateway_payment_id`, `needs_attention`, `attention_note`, `paid_at`
- Feedback.order_item is now one-to-one
- ComplaintCategory: `is_service_request`

**Behaviour:** guest removed; takeaway added; GST now applies after discount; points deducted only on payment; no signals for money.

**Diagrams**
- ER: use section 5.6.
- Class: add `OrderItem` (Order → OrderItem → MenuItem), `Table`, `Feedback`, `Category`; `ItemCombination` points to two MenuItems.
- Use case: remove guest; add dine-in/takeaway, join table, cancel order, call waiter, assisted order, mark out of stock, force close, verify table, reorder.
- Activity: login first, then dine-in or takeaway; add the prepay branch.
- Sequence: login, order placement (request ID, order type), billing (verification, `settle_bill`), new takeaway, join-table and table-verification diagrams.

## 18. Known limitations (say these openly in the viva)
Category and tag names are English only. No in-app refunds. No table transfer or merge. No SMS gateway by default (OTP is simulated). Polling instead of real push. SQLite suits a single restaurant demo, not heavy load. QR codes are static; remote fake dine-in orders are stopped by waiter verification, which works only if the waiter really checks the table.
