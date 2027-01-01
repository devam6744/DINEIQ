# DineIQ — Viva Preparation Notes

This document summarizes architectural decisions, design rationales, and likely viva questions per SDLC phase.

---

## Phase 0: Project Setup & Architecture Foundations

### How It Works
DineIQ uses a modular Django 5.2 LTS monolith organized by domain apps (`accounts`, `tables`, `menu`, `orders`, `complaints`, `recommendations`, `dashboard`) with a single `config/` configuration package. Settings are loaded from `.env` via `python-dotenv`, keeping secrets out of Git. SQLite is configured with `WAL` (Write-Ahead Logging), a 20-second busy timeout, and `IMMEDIATE` transactions so concurrent reads and writes from customer phones, kitchen screens, and waiter panels do not lock each other out unnecessarily. Django's `DatabaseCache` backend is configured for OTP and rate-limiting without needing Redis.

### Why It Was Designed This Way
- **No external broker/cache (Redis/Celery) or JS build chain:** Keeping to server-rendered Django templates, SQLite WAL, and WhiteNoise ensures the whole system starts reliably with a single `python manage.py runserver` command during a live demo.
- **Deferring initial migrations until `StaffUser` exists:** Django strongly requires `AUTH_USER_MODEL` to be set *before* the very first migration runs (`auth` and `admin` tables depend on the user model's foreign key). Leaving migrations unrun in Phase 0 preserves a clean database state for Phase 1.

### Likely Viva Questions & Answers
1. **Q: Why did you configure SQLite with `WAL` mode and `transaction_mode: IMMEDIATE`?**
   **A:** Standard SQLite uses rollback journaling, where writers block readers and vice versa. `PRAGMA journal_mode=WAL` allows concurrent readers (e.g., polling kitchen/waiter feeds) while a write happens, and `IMMEDIATE` acquires the write lock at the start of a transaction so two overlapping transactions fail predictably within `timeout=20` instead of deadlocking midway.
2. **Q: Why use `python-dotenv` and `.env.example` instead of putting settings directly in `settings.py`?**
   **A:** Hardcoding `SECRET_KEY`, Razorpay secrets, or `LLM_API_KEY` in source control is a major security risk. `.env` holds environment-specific secrets and is excluded via `.gitignore`, while `.env.example` documents required keys without exposing values.

---

## Phase 1: Domain Models, Database Constraints & Demo Seeding

### How It Works
The domain is split across six focused Django apps (`accounts`, `tables`, `menu`, `orders`, `complaints`, `recommendations`). Business invariants are enforced at two layers: Python/Django model validation (`MenuItemTag.clean()` ensuring `tag.section == menu_item.category`, 2 MB image size check) and SQLite database constraints (`CheckConstraint` on enums and numeric bounds like `quantity 1..20`, `rating 1..5`, `price > 0`, `item_a_id < item_b_id`; partial `UniqueConstraint` ensuring at most one open session per `Table` when `table IS NOT NULL` and one open session per `Customer` owner). `StaffUser` extends `AbstractUser` with a required `role` and cannot be deleted in Django Admin (only deactivated). `seed_demo` populates 3 staff roles, 6 tables with QR PNGs, a takeaway QR, 4 categories, 20 bilingual (`en`/`hi`) items, tags, and 6 complaint categories idempotently.

### Why It Was Designed This Way
- **Separate `Customer` model vs `StaffUser` (`AUTH_USER_MODEL`):** Customers authenticate via phone OTP and table sessions, not staff username/password credentials. Separating them prevents privilege confusion and keeps staff permissions clean.
- **Partial `UniqueConstraint` on `TableSession`:** Takeaway sessions have `table=NULL`, so a normal unique constraint on `table` isn't enough; filtering the constraint with `condition=Q(status__in=["active", "bill_requested"], table__isnull=False)` guarantees multiple concurrent takeaway sessions work while preventing double-booked dine-in tables even under race conditions.
- **Symmetric `ItemCombination` constraint (`item_a_id < item_b_id`):** Storing pairs strictly ordered prevents duplicate `(A, B)` and `(B, A)` rows for the same combo.

### Likely Viva Questions & Answers
1. **Q: Why enforce constraints in the database (`CheckConstraint` / `UniqueConstraint`) when you already validate in Python services?**
   **A:** Application checks can be bypassed by concurrent requests or scripts, whereas database constraints guarantee integrity atomically at commit time (e.g., two customers cannot simultaneously open two active sessions on Table 3).
2. **Q: Why is `TableSession.table` nullable (`null=True`) with `on_delete=PROTECT`?**
   **A:** A `NULL` table cleanly models a standalone takeaway session without creating fake tables, while `PROTECT` prevents accidentally deleting a physical table that has historical orders and GST bills attached.

---

## Phase 2: Compulsory OTP Login, Session Security & Staff Role Guards

### How It Works
Customers sign in via a 3-step OTP flow (`/login/` → `/login/verify/` → `/login/name/` for first-time guests). `accounts/services/otp.py` normalizes phone numbers to 10 digits, enforces a 30-second resend cooldown and a 5-per-hour send cap in Django's `DatabaseCache`, generates a 6-digit code using Python's `secrets` module, and stores only an HMAC-SHA256 salted hash (`300 s` expiry, max 3 wrong attempts before challenge invalidation). On verification, `login_customer()` rotates the session key (`cycle_key()`) and sets a 30-day session expiry; `login_staff()` enforces a 12-hour session expiry. Access is guarded by `@customer_required` (enforcing non-empty name) and `@staff_role_required(*roles)`.

### Why It Was Designed This Way
- **Hashed OTPs in `DatabaseCache` instead of plaintext DB columns:** Keeps ephemeral verification challenges separate from permanent `Customer` records, cleans up automatically via TTL, and prevents plaintext OTP exposure if cache rows are inspected.
- **Session key rotation (`cycle_key()`) and role decorators:** Rotating the session identifier upon authentication mitigates session fixation attacks. Returning HTTP `403` on wrong staff roles and `401` when unauthenticated cleanly distinguishes missing login from insufficient privilege.

### Likely Viva Questions & Answers
1. **Q: Why do you store an HMAC hash of the OTP instead of the 6-digit OTP itself, and why use `secrets.randbelow` instead of `random.randint`?**
   **A:** `random` uses a predictable Mersenne Twister PRNG, whereas `secrets` uses the OS cryptographic RNG (`CSPRNG`). Hashing with `hmac.compare_digest` ensures plaintext OTPs are never persisted and prevents timing side-channel comparisons.
2. **Q: Why rotate the session key on login (`cycle_key()`) and restrict `?next=` redirects?**
   **A:** Rotating the session key stops session fixation (where an attacker tricks a victim into using a known session ID before login). Validating `?next=` against `url_has_allowed_host_and_scheme` prevents open-redirect phishing after login.

---

## Phase 3: Table & Takeaway QR Entry, Sessions, Join Codes & Force-Close

### How It Works
Scanning `/menu/<table_uuid>/` or `/takeaway/` never creates a `TableSession` anonymously (`BR-05`); it enforces OTP login first. Once authenticated, `start_dinein_session()` creates a `TableSession` with a 4-digit `join_code` and sets `Table.is_active_session = True` inside `transaction.atomic()`, while `start_takeaway_session()` creates a session with `table=None`. If another customer owns an open session on that table, `join_table_session()` prompts for the 4-digit code (5 wrong attempts trigger a 10-minute `DatabaseCache` lockout) and stores `joined_session_id` in the member's HTTP session without overwriting the owner (`T-02`). Waiter/Admin can force-close any unpaid session via `/api/waiter/sessions/<id>/close/` with a mandatory reason, atomically cancelling unserved orders and freeing the table (`T-17`). Idle sessions with no non-cancelled orders expire after 30 minutes via `expire_stale()`.

### Why It Was Designed This Way
- **Storing Owner in DB (`TableSession.customer`) and Member in HTTP Session:** Allows an owner to recover their table seamlessly even if they log in on another phone, while forcing members on new devices to re-verify the 4-digit join code (`BR-09`).
- **Central `expire_stale()` service called on entry & feeds:** Avoids needing background Celery/Redis workers while guaranteeing stale tables are cleaned up right before a new guest scans a QR code.

### Likely Viva Questions & Answers
1. **Q: How do you prevent two customers from opening two separate sessions on the same empty table at the exact same millisecond?**
   **A:** Both a conditional DB check inside `transaction.atomic()` (`IMMEDIATE` SQLite transaction mode) and the partial `UniqueConstraint` (`uniq_open_session_per_table`) enforce that only one open (`active` or `bill_requested`) session can exist per physical table.
2. **Q: Why does a dining session auto-close on table switch when it has zero active orders, yet block switching when orders exist?**
   **A:** Empty sessions are harmless accidental scans, so auto-closing frees the table cleanly; once orders exist, kitchen work or billing is involved, so blocking prevents accidental unpaid walkouts (`BR-10`).

---

## Phase 4: Bilingual Menu, Keyword AI Assistant, Cart & Idempotent Ordering

### How It Works
`menu/services/catalog.py` loads categories, items, tags, and translations (`hi` with automatic `en` fallback) in bulk using `prefetch_related` (no N+1 queries) and powers the rate-limited (10/min) keyword AI assistant (`BR-45`) over available items only. On checkout, `static/js/menu-cart.js` sends only item IDs, quantities, notes, `order_type` (`dine_in` or `takeaway` parcel per `BR-22`), and a per-cart UUID `client_request_id`. `orders/services/ordering.py` rejects orders if any item is unavailable (naming them per `BR-12`), snapshots authoritative server prices (`T-03`), deduplicates repeated `client_request_id` calls (`T-04`), and enforces owner-vs-member cancellation (`BR-16`). Live status updates run via 9-second `setTimeout` polling that pauses when the tab is hidden.

### Why It Was Designed This Way
- **Client sends IDs + `client_request_id`, never prices:** Prevents price-tampering in browser DevTools (`T-03`) and makes double-taps on slow restaurant Wi-Fi return the existing order safely instead of creating duplicates (`T-04`).
- **Pure DOM `textContent` rendering + `setTimeout` polling:** Avoids XSS from cooking notes (`innerHTML` is never used) and prevents overlapping network calls on slow mobile connections (`setTimeout` schedules the next poll only after the current one completes).

### Likely Viva Questions & Answers
1. **Q: How does `client_request_id` prevent duplicate orders when a customer double-taps "Place Order"?**
   **A:** The frontend generates a UUID once per cart edit and sends it with `POST /api/orders/`. `Order.client_request_id` has a database `UNIQUE` constraint; if the same session retries with that UUID, `place_order()` returns the existing order (`HTTP 200`) instead of inserting a second row, while rejecting reuse from a different session (`HTTP 409`).
2. **Q: Why do you copy `MenuItem.price` into `OrderItem.price_at_order` when placing an order?**
   **A:** Menu prices can change later; storing `price_at_order` snapshots the exact price the customer agreed to at order time so historical bills and GST invoices stay accurate.

---

## Phase 5: Kitchen Display System (KDS) & Stock Availability

### How It Works
`orders/views.py` guards `/kitchen/` and all `/api/kitchen/...` endpoints with `@staff_role_required("kitchen", "admin")`. `orders/services/kitchen.py` filters out unverified dine-in orders (`BR-14`), calls `expire_stale()` on feed reads, enforces conditional updates (`filter(pk=..., status=old).update(...)`) inside `transaction.atomic()` for `accept_order()`, `reject_order()`, `start_preparing()`, and `mark_ready()`, blocks `start_preparing()` on unpaid takeaway sessions (`BR-23`), updates ordered `ItemCombination` counts (`item_a_id < item_b_id`) with `F()` when an order is accepted (`BR-19`), allows per-item cancellation with mandatory reasons (`BR-17`), and lets kitchen staff toggle `MenuItem.is_available` live. `static/js/kitchen-kds.js` polls every 8 seconds, seeds `seenKeys` on first load to avoid sound floods, and renders cards safely with `textContent`.

### Why It Was Designed This Way
- **Conditional updates instead of `select_for_update()` (`T-10`):** SQLite ignores `SELECT ... FOR UPDATE`, so filtering on the expected old status and checking the updated row count guarantees two kitchen screens clicking "Accept" at once cannot both succeed; the second gets HTTP `409 Conflict`.
- **Canonical pair ordering (`item_a_id < item_b_id`) for `ItemCombination`:** Prevents duplicate inverse pairs (`(A, B)` vs `(B, A)`) and keeps recommendation statistics accurate with atomic `F("count") + 1` increments.

### Likely Viva Questions & Answers
1. **Q: Why does an accepted takeaway order show "Locked Until Paid" instead of "Start Preparing"?**
   **A:** Blueprint `BR-23` enforces a Pay-First workflow for takeaway: the kitchen accepts the order first (blocking stale/unaccepted stock), the customer pays, and only when `session.status == "paid"` does `start_preparing()` allow preparation.
2. **Q: Why does `accept_order()` check row count after `Order.objects.filter(...).update(...)` before incrementing `ItemCombination`?**
   **A:** Because in a race condition where two kitchen staff click Accept simultaneously, only the single transaction where `.update()` returns `1` proceeds to update `ItemCombination`, ensuring co-occurrence counts are never double-counted (`T-10`, `BR-19`).

---

## Phase 6: Waiter Floor Queue, Table Verification & Assisted Orders

### How It Works
`orders/views.py` guards `/waiter/`, `/waiter/assist/`, and `/api/waiter/...` with `@staff_role_required("waiter", "admin")`. `orders/services/waiter.py` runs `expire_stale()` on every feed read and surfaces a priority queue: unverified dine-in sessions first (`is_urgent` after 3 minutes per `BR-51`), kitchen `ready` orders to serve or hand over, open/acknowledged service requests and complaints (`BR-42`, `BR-43`), pending cash bills, and occupied/free table summaries connected to `force_close_session()`. Waiter-assisted orders (`BR-44`) validate the customer phone and name, open/verify a session inside `transaction.atomic()`, and reuse `place_order(..., staff_user=waiter)` so assisted dine-in orders reach the kitchen immediately (`BR-50`).

### Why It Was Designed This Way
- **Join-code table verification instead of auto-approval (`BR-50`, `BR-51`):** Prevents someone with a saved photo of a static table QR code from sending fake orders to the kitchen from outside the restaurant; the waiter physically verifies the 4-digit join code at the table once per session.
- **Reusing `force_close_session()` and `place_order()`:** Keeps session closure, order cancellation, price snapshotting, and `client_request_id` idempotency in one authoritative service path without duplicating state-machine logic.

### Likely Viva Questions & Answers
1. **Q: What happens when a waiter taps Reject on a fraudulent or empty table verification?**
   **A:** `reject_table_session()` requires a non-empty reason (`HTTP 400` if blank), delegates inside `transaction.atomic()` to `force_close_session()`, marks the session `closed`, cancels all unserved orders (`cancelled_by="staff"`), and sets `Table.is_active_session = False` so real guests can scan immediately (`T-20`).
2. **Q: Why does a waiter have to Acknowledge a complaint before Resolving it, while an Admin can resolve directly from Open?**
   **A:** Blueprint Section 6.3 enforces `open -> acknowledged -> resolved` for waiter accountability (letting the customer see someone accepted responsibility) while allowing admins to resolve escalated issues directly (`BR-43`).

---

## Phase 7: GST Billing, Mock & Razorpay Checkout, Loyalty Points & Invoice

### How It Works
`orders/services/billing.py` computes `subtotal` over non-cancelled items in non-cancelled orders (`T-05`), applies the optional `₹50.00` discount (`100` loyalty points when `subtotal >= 50` and requested by the table owner), calculates `2.5%` CGST + `2.5%` SGST using `Decimal` with `ROUND_HALF_UP` (`BR-29`, `T-06`), and assigns sequential `DIQ-xxxxxx` invoice numbers. Online checkout (`orders/services/payments.py`) supports both Razorpay test orders (over HTTP Basic Auth + HMAC-SHA256 verification) and an offline signed `mock` mode. Both cash (`Mark Paid` by waiter/admin) and verified online payments route through a single `settle_bill()` function inside `transaction.atomic()` that transitions the `Bill` once, deducts redeemed points conditionally, credits `int(total // 10)` points with `F()`, marks the session `paid`, and frees the table (`BR-34`, `T-07`).

### Why It Was Designed This Way
- **Points deducted only inside `settle_bill()` (`BR-30`, `T-14`):** If an online payment fails or the customer abandons Razorpay Checkout, `loyalty_points` remain untouched until payment actually succeeds.
- **No `post_save` signals for money or points:** Signals fire on every save and risk double-crediting when a `Bill` is edited (such as clearing `gateway_order_id`); keeping all balance changes inside one conditional `settle_bill()` transaction makes duplicate webhooks safe (`T-07`).

### Likely Viva Questions & Answers
1. **Q: Why does GST apply *after* subtracting the ₹50 loyalty discount (`450 - 50 = 400 -> 420.00`)?**
   **A:** Per `BR-29` and Indian GST rules on genuine upfront discounts, GST (5% total split into 2.5% CGST + 2.5% SGST) is calculated on the taxable value after discount (`ROUND_HALF_UP` to 2 decimal places).
2. **Q: What happens if a customer pays online after a waiter already marked the bill paid in cash?**
   **A:** `settle_bill()` never double-credits loyalty points (`T-07`); `verify_checkout_payment()` / `handle_webhook_event()` detects the mismatch (`BR-36`), sets `needs_attention = True` with an audit note on the `Bill` for Admin review, and leaves customer balances intact.

---

## Phase 8: Per-Item Feedback, Complaints & Call Waiter

### How It Works
`orders/services/feedback.py` handles `POST /api/feedback/` for served, non-cancelled `OrderItem`s (`BR-39`), enforcing one rating per item (`OneToOneField` on `Feedback`) and scoping permissions (`owner` can rate any item in their session; `member` only their own items; strangers get `404`). `complaints/services.py` handles `POST /api/complaints/` (`BR-40`–`BR-42`) for open sessions and paid takeaway orders awaiting pickup, enforcing a mandatory description on complaints, optional note + single-open-request guard on `"Call Waiter"`, and rate limiting. Live status (`Open -> Acknowledged -> Resolved` + staff note) syncs back into `/menu/` every 9 seconds (`BR-43`).

### Why It Was Designed This Way
- **Analytics separation via `is_service_request` flag (`BR-41`, `T-16`):** Reusing `Complaint` for `"Call Waiter"` lets waiters manage everything in one priority queue while `get_real_complaints_queryset()` filters `category__is_service_request=False` so routine water/spoon calls never inflate complaint metrics.
- **Polling guard while rating (`openRateItemId !== null`):** Prevents the 9-second status poll from resetting the inline star picker or erasing typed comments while the diner is reviewing a dish.

### Likely Viva Questions & Answers
1. **Q: Can a table member rate another guest's dish or call the waiter?**
   **A:** Per `BR-39` and `BR-40`, any session participant can raise a complaint or call the waiter while the visit is active, whereas item ratings are strictly scoped: the table owner can rate any served item in the session, and a member can rate only items they ordered themselves.
2. **Q: Why does a paid takeaway order still allow raising complaints until marked `Served`?**
   **A:** Takeaway orders are prepaid before cooking (`BR-23`), so while food is still preparing or ready at the counter the customer may need to report delays or issues (`BR-40`), closing complaint submission once picked up (`served`).

---

## Phase 9: Recommendations, Custom Admin Analytics, Bestsellers & Day-End Report

### How It Works
`recommendations/services.py` powers `GET /api/recommendations/` by reading `ItemCombination` counts (incremented once when kitchen accepts an order per `BR-19`), excluding items already in the cart or out of stock, and returning up to 3 suggestions inside the `/menu/` cart drawer (`BR-20`). `dashboard/services.py` aggregates paid bills (`BR-47`), non-cancelled item quantities from paid sessions, real complaints excluding `Call Waiter` (`T-16`), and flagged `needs_attention` bills into `/dashboard/` using vendored offline `Chart.js` (`static/vendor/chart.umd.min.js`). `refresh_bestsellers` (`BR-48`) replaces old `Bestseller` tags with the top 5 items per category over 30 days, and `/dashboard/day-end/` (`BR-49`) reconciles cash per staff member, online totals, cancellations, and unpaid closed sessions.

### Why It Was Designed This Way
- **Vendored `Chart.js` in `static/vendor/` instead of CDN:** College vivas and restaurant LAN demos can lose internet access; hosting `chart.umd.min.js` locally guarantees analytics charts work 100% offline.
- **Timezone-aware `[start_dt, end_dt]` filtering instead of `__date` lookups:** SQLite stores UTC timestamps when `USE_TZ=True`; explicit local IST day boundaries prevent midnight boundary miscounts between UTC and IST (`Asia/Kolkata`).

### Likely Viva Questions & Answers
1. **Q: Why does revenue on `/dashboard/` only count `Bill` rows with `payment_status='paid'` rather than summing all `Order`s?**
   **A:** Pending, cancelled, or walkout orders do not represent settled cash/online income (`BR-47`); counting only `paid` `Bill`s ensures revenue matches actual bank/cash drawer totals on the Day-End Report (`BR-49`).
2. **Q: How are recommendations calculated without running slow joins on every menu load?**
   **A:** Co-occurrence counts are incrementally maintained in `ItemCombination` when orders are accepted (`F("count") + 1`), so `/api/recommendations/` only scans small pre-aggregated pair counts when the customer opens their cart (`BR-20`).

---

## Phase 10: Optional Gemini LLM Layer & Keyword Fallback (`BR-46`)

### How It Works
When `LLM_ENABLED=True` and `LLM_API_KEY` is configured in `.env`, `menu/services/catalog.py` calls `menu/services/llm.py:query_llm_menu()` (`gemini-3.5-flash-lite` over the Gemini Interactions REST endpoint with a strict `5 s` timeout). Only anonymized available menu items (`id`, `name`, `category`, `food_type`, `price`, `tags`, short `description`) and the guest's search query are sent—never phone numbers, names, or session IDs. The server validates returned IDs against `is_available=True`, drops any unknown or out-of-stock IDs, renders all text via `textContent`, and falls back automatically to `_keyword_search()` on any network error, timeout, or quota failure.

### Why It Was Designed This Way
- **Server-side ID whitelist instead of trusting LLM text/prices:** An LLM can hallucinate dish names, wrong prices, or sold-out items; having the model return `item_ids` and hydrating cards from Django's database prevents price or availability hallucinations (`BR-46`).
- **Standard library `urllib.request` instead of extra SDK dependencies:** Keeps `requirements.txt` lean and predictable for offline viva demos while enforcing an exact 5-second socket timeout.

### Likely Viva Questions & Answers
1. **Q: What happens during a demo if internet fails or the Gemini free-tier quota is exceeded?**
   **A:** `query_llm_menu()` catches network/HTTP/timeout exceptions (`timeout=5`), logs a warning without exposing the API key, and returns `None`, so `search_assistant()` seamlessly falls back to `_keyword_search()` with HTTP `200` (`BR-46`).
2. **Q: How do you protect customer privacy when calling the external Gemini API?**
   **A:** `query_llm_menu()` constructs the prompt exclusively from public menu catalog fields and the dish query; `Customer.phone_number`, `Customer.name`, and `TableSession.id` are never included in the request payload (`BR-46`, Section 11).

---

## Custom Admin CRUD Suite & Seeded Analytics

### How It Works
Every Admin operational task now lives inside custom Stitch-styled `/dashboard/` pages (`templates/dashboard/{menu_manage,tables_manage,staff_manage,complaints_manage}.html`) backed by `dashboard/admin_crud.py` and protected by `@staff_role_required("admin")`, with zero `/admin/` links exposed in the UI. `seed_demo` includes `_seed_demo_analytics()` to populate idempotent paid cash and online bills (`DIQ-SEED-001`..`007`), item co-occurrences, dish ratings, a flagged attention bill, and sample complaints while keeping all dining tables free.

### Why It Was Designed This Way
- **Custom domain-validated CRUD views instead of default Django `/admin/`:** Enforces DineIQ-specific invariants directly (category-matched tags, 2 MB dish images, automatic QR PNG generation when adding tables, and staff deactivation without deletion per Section 5.1) inside the same mobile-first Stitch UX as Kitchen and Waiter panels.
- **Idempotent `DIQ-SEED-` guard in `seed_demo`:** Running `seed_demo` repeatedly populates rich analytics once without duplicating bills, distorting revenue totals, or occupying live tables.

### Likely Viva Questions & Answers
1. **Q: Why can't the Admin delete a waiter or kitchen user from the Staff Manager page?**
   **A:** Deleting staff rows would break historical audit trails on `TableSession.verified_by`, `Order.accepted_by`, `Order.served_by`, and `Bill.marked_paid_by` (`PROTECT`/`SET_NULL`, Section 5.1). Instead, Admin deactivates `is_active=False`, immediately blocking login while preserving records.
2. **Q: When `seed_demo` adds a `"Call Waiter"` entry alongside food/service complaints, why does `/dashboard/` only show `2` Complaints?**
   **A:** `Call Waiter` uses `ComplaintCategory.is_service_request=True`, which `get_real_complaints_queryset()` excludes (`BR-41`, `T-16`) so routine table service calls never skew restaurant complaint KPIs.

---

## Single-Browser Multi-Role Session Isolation & 2.5s Live Sync

### How It Works
`accounts/middleware.py` (`RoleSessionMiddleware`) and `accounts/services/auth.py` separate Customer auth (`sessionid`, 30 days) from each Staff role's session (`dineiq_kitchen_sid`, `dineiq_waiter_sid`, `dineiq_admin_sid`, 12 hours each, stored in Django's `SessionStore` with rotated keys on login per `BR-03`). Customer bill requests on `/api/bill/request/` always prioritize the verified customer when no `session_id` is passed, while Waiter assisted bills have their dedicated `/api/waiter/sessions/<id>/bill/` endpoint. On the frontend, `menu-cart.js`, `kitchen-kds.js`, and `waiter-panel.js` poll every `2.5 s` with a `4.5 s` `AbortController` timeout, auto-sync on `visibilitychange` / `online`, expose manual Refresh/Sync controls, and persist customer cart items/notes per session in `localStorage`.

### Why It Was Designed This Way
- **Role-scoped cookies instead of one shared `sessionid`:** In live demos and multi-tab testing on one browser, logging in as Waiter or Admin previously overwrote `request.user` and rotated `csrftoken`, causing Customer `Request Bill` calls to enter the staff branch (`"Valid session_id is required."`) and breaking open tabs with 403 CSRF errors.
- **2.5s non-overlapping `setTimeout` + `AbortController` + `localStorage` cart:** Eliminates stale kitchen/waiter queues on Wi-Fi hiccups, prevents frozen order timelines after button clicks inside `#orders-container`, and keeps customer carts intact across language switches (`en`/`hi`) and page reloads.

### Likely Viva Questions & Answers
1. **Q: If Customer, Waiter, Kitchen, and Admin are all signed in on one browser, can a Customer still call `/kitchen/` or `/waiter/`?**
   **A:** No. Each role middleware lookup only resolves the cookie matching that panel's allowed roles, and every view and API still enforces `@customer_required` or `@staff_role_required(...)`, returning `403` or redirecting to `/staff/login/` if the required role session is missing.
2. **Q: Why does polling use `setTimeout` after `fetch` finishes instead of `setInterval`?**
   **A:** On slow mobile networks, `setInterval` stacks overlapping requests; scheduling the next `2.5 s` timer in `finally` after `AbortController` finishes guarantees at most one poll is in flight per tab at any moment.

---

## Full-Screen Culinary Ember & Espresso UI Architecture

### How It Works
All customer, kitchen, waiter, and custom admin templates share one cohesive CSS token system (`static/css/dineiq.css`) built on **Culinary Ember (`#C84B31`)**, **Roasted Espresso (`#1C1917`)**, **Saffron Gold (`#D97706`)**, and **Warm Alabaster (`#FAF8F5`)**. On `/menu/`, desktop users get a full-viewport 3-zone workspace (sticky Category Rail, AI Search + Dish Grid, and tabbed Cart / Live Orders & Bill Dock) that adapts to a 2-zone tablet view and a sticky bottom cart bar + slide-up sheet on `360 px` phones. Clicking any dish opens a Product Detail & Add-On modal (`#dish-detail-backdrop`) whose spice and prep chips compose safely into `OrderItem.note` (`<= 200` chars), while the topbar Profile button opens a Loyalty Wallet slide-over drawer. All Admin screens extend `templates/dashboard/_base.html` with a persistent dark-espresso sidebar and zero `/admin/` dependency.

### Why It Was Designed This Way
- **Composing add-ons into `OrderItem.note` (`<= 200` chars):** Delivers an e-commerce product customization experience (spice level, prep modifiers, custom notes) without altering database schemas or breaking server-side price integrity (`BR-11`).
- **Pure CSS animations + `textContent` DOM rendering:** Keeps the frontend 100% dependency-free (plain HTML/CSS/JS), preserves XSS safety across all user-entered notes and complaints, and respects `prefers-reduced-motion`.

### Likely Viva Questions & Answers
1. **Q: Can dish add-on chips in the Product Detail modal alter the dish price on the client side?**
   **A:** No. Add-ons and spice preferences compose into `OrderItem.note` only; the server continues to calculate all totals exclusively from `MenuItem.price` in the database (`BR-11`, `T-03`).
2. **Q: How does the custom Admin console stay completely independent of Django's built-in `/admin/`?**
   **A:** All catalog, table/QR, staff, complaint, day-end, and Chart.js analytics views are served under `/dashboard/*` via `dashboard/views.py` and `dashboard/admin_crud.py`, sharing `templates/dashboard/_base.html` and protected by `@staff_role_required("admin")`.








## V2 Enhancements (UI/UX, Paid Add-ons, AI Nutrition, Kitchen Stability & Full Admin Control)
- **How it works:**
  - `MenuAddOn` stores dish-specific paid extras (`price`), and `place_order()` computes `price_at_order = menu_item.price + addon_total` strictly on the server inside `transaction.atomic()`, snapshotting selected add-ons in `OrderItem.addons_snapshot`.
  - `catalog.py` aggregates `Feedback` ratings and recent reviews per dish in a single query (`_build_ratings_map`) so guests see ratings/reviews before and after ordering.
  - `kitchen-kds.js` diffs each order card by JSON signature before updating the DOM, preventing polling flicker every 2.5 s; `mark_ready()` accepts both `accepted` and `preparing` while enforcing the unpaid takeaway lock (`BR-23`).
  - `llm.py` + `catalog.py` handle both dish picks and general nutrition/food Q&A, while `OTP_MODE=smtp` is wired in standby in `accounts/services/otp.py`.
- **Viva Q&A:**
  1. *Q: Why do you snapshot add-on names and prices in `OrderItem` instead of only linking `MenuAddOn`?*  
     *A: If the admin later changes an add-on's price or deletes it, historical bills and tax invoices must still show the exact price paid at order time.*
  2. *Q: How does the kitchen screen stay stable during 2.5-second polling?*  
     *A: Each order card stores a serialized signature (`data-kds-sig`); on every poll, unchanged cards are left untouched in the DOM instead of clearing and rebuilding the entire grid.*
