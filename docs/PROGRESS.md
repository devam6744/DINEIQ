# DineIQ — Implementation Progress

**Current Phase:** Phase 8 (Feedback, Complaints & Call Waiter) — Completed
**Next Phase:** Phase 9 (Recommendations, Custom Admin Dashboard `/dashboard/`, Bestsellers, Day-End Report) — Awaiting owner approval

## Decisions Made
- **Waiter-assisted billing (BR-27 / BR-44):** Approved Option B. Waiter/Admin may request/generate a bill (`redeem_points=False` locked) **only** for waiter-assisted sessions where `placed_by_staff` is set on an order; normal phone sessions remain strictly owner-only per Blueprint Section 4.
- **Session expiry (BR-10 / BR-24):** Approved Option A. Follow BR-10 (close sessions with no non-cancelled order after 30 min) and BR-24 (expire unpaid takeaway sessions 15 min after first accepted order) literally.
- **Dependencies (Section 3.1):** Keep strictly to required Blueprint Section 3.1 dependencies in `venv/` + `requirements.txt`.
- **Static files storage:** Use `whitenoise.storage.CompressedStaticFilesStorage` with `WHITENOISE_USE_FINDERS = True`.
- **UI/UX Visual Direction:** Owner chose **Stitch Minimalist Clean Surface** (`#1F6F4A` Leaf, `#E3A21A` Turmeric, `#B3261E` Chilli, `#F3F5F4` Steel, `#17201C` Ink, self-hosted `Mukta`, custom SVG logo, real culinary dish photos in `static/img/dishes/`, zero emojis).
- **Temporary Dev Quick-Access & Demo OTP:** Added `DEBUG=True`-only quick-login shortcuts (`/dev/quick-login/customer/` & `/dev/quick-login/staff/` + dev shortcut panel on `/`, `/login/`, `/staff/login/`) and `OTP_MODE=demo` (`123456`, strictly `DEBUG=True`-only) per owner request for local testing; both are blocked when `DEBUG=False` and **must be switched back (`OTP_MODE=console` + remove dev shortcuts) in Phase 11 hardening**.

## Completed
- **Phase 0 (Setup):** Repo, `.env.example`, `venv/`, `requirements.txt`, Django 5.2 settings, docs.
- **Phase 1 (Models, Constraints, Migrations, Admin, `seed_demo`):** All 6 domain apps, DB constraints, admin inlines/no-delete staff, `tables/qr.py`, `seed_demo`, 8 tests passing.
- **Phase 2 (Staff Auth & Roles; Customer OTP):** Hashed OTP service (`OTP_MODE=console` + `DEBUG`-only `demo`), 30d/12h sessions with key rotation, `@customer_required` + `@staff_role_required`, Stitch auth templates, 7 tests passing.
- **Phase 3 (Table & Takeaway QR, Sessions, Join Code):** `expire_stale()`, `tables/services/sessions.py` (join code 5-try lockout, force-close, 30-min idle expiry, table switching), 6 tests passing.
- **Phase 4 (Menu, Languages, Cart, Order Placement, Keyword Assistant):**
  - `menu/services/catalog.py`: bilingual (`en`/`hi` with `en` fallback) menu sections, veg/non-veg/egg badges, real culinary photos (`static/img/dishes/*.jpg`), keyword AI dish finder (`BR-45`, 10 queries/min rate limit, available items only, optional `under/below <price>` filter).
  - `orders/services/ordering.py`: `place_order()` (server-side `MenuItem.price` & `is_available`, `client_request_id` UUID idempotency + cross-session conflict guard, qty 1–20 / ≤ 30 lines / note ≤ 200 chars, dine-in Parcel option `BR-22`, active-session gate), `cancel_customer_order()` (`awaiting_kitchen` only, owner any / member own), `get_session_status_payload()`.
  - Routes & Stitch UI: `/menu/`, `/api/assistant/`, `/api/orders/`, `/api/orders/<id>/cancel/`, `/api/sessions/<id>/status/`, `static/js/menu-cart.js` (9s `setTimeout` polling pausing when hidden, `textContent`-only DOM rendering, sticky cart bar & bottom sheet), `templates/menu/menu.html`.
  - Tests: `tests/test_phase4_ordering.py` (`T-03`, `T-04`, `BR-11`–`BR-16`, `BR-22`, `BR-45`, IDOR 404) — full suite (26 tests) passing; verified at `360x800` in live browser.
- **Phase 5 (Kitchen Panel / KDS):**
  - `orders/services/kitchen.py`: `get_kitchen_feed_payload()` (calls `expire_stale()`, filters out unverified dine-in sessions per `BR-14`), `accept_order()` (conditional update `awaiting_kitchen -> accepted` + `ItemCombination` pair increments with `F()` per `BR-19`), `reject_order()` (mandatory reason, reverts `bill_requested` session to `active`), `start_preparing()` (blocks unpaid takeaway sessions per `BR-23` / `T-09`), `mark_ready()`, `cancel_order_item()` (mandatory reason, blocks paid takeaway per `BR-25`, cancels order if no uncancelled items remain per `BR-17`), and `toggle_menu_item_availability()`.
  - `accounts/services/auth.py`: updated `get_staff_home_url()` to route kitchen staff to `/kitchen/`.
  - Routes & Stitch KDS UI: `/kitchen/` and `/api/kitchen/...` endpoints guarded by `@staff_role_required("kitchen", "admin")`, `templates/orders/kitchen_panel.html`, `static/js/kitchen-kds.js` (filter tabs with live counts, `Enable Alerts` sound/title toggle seeded on load, mandatory reason modal, `Stock / Menu` availability drawer, 8s polling, `textContent` rendering), and responsive KDS styles in `static/css/dineiq.css`.
  - Tests & browser check: `tests/test_phase5_kitchen.py` (`BR-14`, `BR-17`, `BR-18`, `BR-19`, `BR-23`, `BR-25`, `T-09`, `T-10`, `T-13`, permissions) passing and verified in headless browser at `1280x800` and `360x800`.
- **Phase 6 (Waiter Panel, Alerts, Assisted Order, Table Verification):**
  - `orders/services/waiter.py`: `get_waiter_feed_payload()` (calls `expire_stale()`, prioritizes unverified tables with urgent `>= 3 min` flags, ready orders to serve/pick up, open/acknowledged complaints & Call Waiter requests, and live Table summary), `verify_table_session()` (`BR-50`, `T-19` conditional update), `reject_table_session()` (`BR-51`, `T-20` delegating to `force_close_session`), `mark_order_served()`, `place_assisted_order()` (`BR-44`, reuses `normalize_phone`, `start_dinein_session`/`start_takeaway_session`, and `place_order(..., staff_user=waiter)` with auto-verification), `acknowledge_complaint()`, and `resolve_complaint()` (`BR-43`, Section 6.3).
  - `accounts/services/auth.py`: updated `get_staff_home_url()` to route waiter staff to `/waiter/`.
  - Routes & Stitch UI: `/waiter/`, `/api/waiter/feed/`, `/waiter/assist/`, `/api/waiter/sessions/<id>/{verify,reject}/`, `/api/waiter/orders/<id>/served/`, `/api/waiter/complaints/<id>/{acknowledge,resolve}/`, plus wired existing `/api/waiter/sessions/<id>/close/` in Tables tab; `templates/orders/waiter_panel.html`, `templates/orders/waiter_assist.html`, `static/js/waiter-panel.js`, `static/js/waiter-assist.js`, and mobile-first Stitch styles in `static/css/dineiq.css`.
  - Tests & browser check: `tests/test_phase6_waiter.py` (`T-19`, `T-20`, `BR-43`, `BR-44`, `BR-50`, `BR-51`, permissions, `ready -> served`) passing and verified in live browser at `360x800` and `1280x800`.
- **Phase 7 (Billing, Mock & Razorpay Payments, Loyalty, Invoice PDF, Order History & Reorder):**
  - `orders/services/loyalty.py`: `compute_discount()` (`100 pts -> ₹50` before GST), `compute_points_earned()` (`int(total // 10)`), and `apply_loyalty_settlement()` (conditional deduction + atomic `F()` credit inside `settle_bill()`).
  - `orders/services/billing.py`: `request_bill()` (`BR-27`–`BR-29`, `ROUND_HALF_UP` GST 2.5% CGST + 2.5% SGST, Option B assisted bill `redeem_points=False`), `cancel_bill_request()` (`BR-31`, preserves `DIQ-xxxxxx` & clears `gateway_order_id`), `render_invoice_response()` (WeasyPrint PDF with automatic print-friendly HTML fallback per `BR-37`), `get_customer_history_payload()` (`BR-38`), and `build_reorder_payload()` (`BR-52`, `T-21`).
  - `orders/services/payments.py`: `create_online_payment_order()` (Razorpay Orders REST API via `urllib` + Basic Auth or offline `mock` mode), `settle_bill()` (`BR-34`, `T-07`, frees table & marks session `paid` once), `verify_checkout_payment()` (`BR-33`, `BR-36`, `T-18`), `handle_webhook_event()` (CSRF-exempt signature verification + `needs_attention` flagging), and `mark_cash_bill_paid()` (`BR-32`).
  - `tables/services/sessions.py` + `tables/views.py`: added `get_latest_trackable_session()` so paid takeaway customers continue tracking kitchen/pickup state on `/menu/` (`Section 8.2`).
  - Routes & Stitch UI: `/api/bill/{request,cancel,pay}/`, `/api/payments/{verify,mock-complete,webhook}/`, `/api/waiter/bills/<id>/mark-paid/`, `/bills/<id>/pdf/`, `/orders/history/`, `/api/orders/<id>/reorder/`, plus `/menu/` Stitch billing & loyalty panel, `templates/orders/history.html`, `templates/orders/invoice.html`, and Waiter Cash `Mark Paid` + `Request Assisted Bill` wiring.
  - Tests & browser check: `tests/test_phase7_billing.py` (`T-05`–`T-08`, `T-11`, `T-12`, `T-14`, `T-15`, `T-18`, `T-21`, Option B, Razorpay/Mock HMAC, PDF/HTML) passing and verified in live browser at `360x800` and `1280x800`.
- **Phase 8 (Feedback, Complaints & Call Waiter):**
  - `complaints/services.py`: `get_real_complaints_queryset()` (excludes `is_service_request=True` per `BR-41` & `T-16`), `session_can_complain()` (`BR-40`: open sessions OR paid takeaway with unserved orders), `raise_complaint_or_call()` (mandatory description for complaints, optional description & 1 open request per session for Call Waiter, 10/10-min rate limit).
  - `orders/services/feedback.py`: `submit_item_feedback()` (`BR-39`: served non-cancelled items only, once per `OrderItem`, owner any item / member own item / stranger `404`).
  - `orders/services/ordering.py` & `orders/services/billing.py`: updated order/history serializers to surface `can_rate`, `feedback`, live `complaints`, `has_open_call_waiter`, and `can_complain`.
  - Routes & Stitch UI: `/api/feedback/`, `/api/complaints/`, inline 1–5 SVG star rating controls on `/menu/` and `/orders/history/`, and `Service & Support` live Call Waiter / Report Issue card on `/menu/` synced with `/waiter/`.
  - Tests & browser check: `tests/test_phase8_feedback.py` (`BR-39`–`BR-43`, `T-16`) passing and verified at `360x800` and `1280x800`.

## Pending
- Phase 9: Recommendations UI on `/menu/`, Custom Admin Dashboard (`/dashboard/`), Analytics, Bestseller Refresh & Day-End Report (`BR-20`, `BR-47`–`BR-49`, `T-16`).
- Phases 10–11 per Blueprint Section 14 (optional LLM layer + Phase 11 security hardening).

## Known Issues / Notes
- On Windows without GTK/Pango runtime (`libgobject-2.0-0`), WeasyPrint raises `OSError` and `/bills/<id>/pdf/` cleanly falls back to the print-friendly HTML invoice (`templates/orders/invoice.html`) per `BR-37` & Section 16; WeasyPrint PDF generation is also covered with mocked WeasyPrint in `tests/test_phase7_billing.py`.
