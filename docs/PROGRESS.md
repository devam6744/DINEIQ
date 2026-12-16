# DineIQ — Implementation Progress

**Current Phase:** Phase 3 (Table & Takeaway QR, Sessions, Join Code) — Completed
**Next Phase:** Phase 4 (Menu, Languages, Cart, Order Placement, Keyword Assistant) — Awaiting owner approval

## Decisions Made
- **Waiter-assisted billing (BR-27 / BR-44):** Approved Option B. Waiter/Admin may request/generate a bill (`redeem_points=False` locked) **only** for waiter-assisted sessions where `placed_by_staff` is set on an order; normal phone sessions remain strictly owner-only per Blueprint Section 4.
- **Session expiry (BR-10 / BR-24):** Approved Option A. Follow BR-10 (close sessions with no non-cancelled order after 30 min) and BR-24 (expire unpaid takeaway sessions 15 min after first accepted order) literally.
- **Dependencies (Section 3.1):** Keep strictly to required Blueprint Section 3.1 dependencies in `venv/` + `requirements.txt`.
- **Static files storage:** Use `whitenoise.storage.CompressedStaticFilesStorage` with `WHITENOISE_USE_FINDERS = True`.
- **UI/UX Visual Direction:** Owner chose **Stitch Minimalist Clean Surface** (`#1F6F4A` Leaf, `#E3A21A` Turmeric, `#B3261E` Chilli, `#F3F5F4` Steel, `#17201C` Ink, self-hosted `Mukta`, custom SVG logo, zero emojis).
- **Temporary Dev Quick-Access & Demo OTP:** Added `DEBUG=True`-only quick-login shortcuts (`/dev/quick-login/customer/` & `/dev/quick-login/staff/` + dev shortcut panel on `/`, `/login/`, `/staff/login/`) and `OTP_MODE=demo` (`123456`, strictly `DEBUG=True`-only) per owner request for local testing; both are blocked when `DEBUG=False` and **must be switched back (`OTP_MODE=console` + remove dev shortcuts) in Phase 11 hardening**.

## Completed
- **Phase 0 (Setup):** Repo, `.env.example`, `venv/`, `requirements.txt`, Django 5.2 settings, docs.
- **Phase 1 (Models, Constraints, Migrations, Admin, `seed_demo`):** All 6 domain apps, DB constraints, admin inlines/no-delete staff, `tables/qr.py`, `seed_demo`, 8 tests passing.
- **Phase 2 (Staff Auth & Roles; Customer OTP):** Hashed OTP service (`OTP_MODE=console`), 30d/12h sessions with key rotation, `@customer_required` + `@staff_role_required`, Stitch auth templates, 6 tests passing.
- **Phase 3 (Table & Takeaway QR, Sessions, Join Code):**
  - `orders/services/expiry.py` + `manage.py expire_stale`: `expire_stale()` closing 30-min idle sessions (`BR-10`) and 15-min unpaid takeaway sessions (`BR-24`), updating `Table.is_active_session` atomically.
  - `tables/services/sessions.py`: `start_dinein_session()`, `start_takeaway_session()`, `join_table_session()` (4-digit code, 5 wrong tries → 10-min lockout, owner never overwritten, owner auto-restores across devices while members re-enter code), `force_close_session()` (mandatory reason, cancels unserved orders, frees table), `BR-10` table-switch cleanup/conflict guidance.
  - Views & Stitch templates (`table_entry.html`, `takeaway_entry.html`, `join_table.html`, `session_active.html`, `session_conflict.html`) + `/api/waiter/sessions/<id>/close/`.
  - Tests: `tests/test_phase3_sessions.py` (`T-02`, `T-17`, `BR-05`–`BR-10`, `BR-21`, `DEBUG` quick-login gate) — full suite (20 tests) passing; verified at `360x800` in live browser.

## Pending
- Phase 4: Bilingual (`en`/`hi`) Menu, food-type marks, cart, order placement (`client_request_id` idempotency, server-side price/availability), parcel option, keyword AI assistant (`BR-11`–`BR-16`, `BR-22`, `BR-45`, `T-03`, `T-04`).
- Phases 5–11 per Blueprint Section 14 (including removing temporary `DEBUG` quick-access in Phase 11).

## Known Issues / Notes
- `OTP_MODE=console` active for demo/testing; SMS gateway adapter plugs into `_deliver_otp()` later.
- `WeasyPrint` runtime GTK/Pango availability on Windows will be verified in Phase 7 (HTML fallback covers failures per BR-37).
