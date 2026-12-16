# DineIQ — Implementation Progress

**Current Phase:** Phase 4 (Menu, Languages, Cart, Order Placement, Keyword Assistant) — Completed
**Next Phase:** Phase 5 (Kitchen Panel) — Awaiting owner approval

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

## Pending
- Phase 5: Kitchen Panel (`/kitchen/`, `/api/kitchen/orders/`, `accept`/`reject`/`preparing`/`ready`, item cancel, availability toggle, `ItemCombination` updates, sound/badge alerts, `BR-17`–`BR-19`, `BR-23`, `BR-26`, `T-09`, `T-10`, `T-13`).
- Phases 6–11 per Blueprint Section 14 (including removing temporary `DEBUG` quick-access and `OTP_MODE=demo` in Phase 11).

## Known Issues / Notes
- `WeasyPrint` runtime GTK/Pango availability on Windows will be verified in Phase 7 (HTML fallback covers failures per BR-37).
