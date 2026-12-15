# DineIQ — Implementation Progress

**Current Phase:** Phase 2 (Staff Auth, Roles & Customer OTP) — Completed
**Next Phase:** Phase 3 (Table & Takeaway QR, Sessions, Join Code) — Awaiting owner approval

## Decisions Made
- **Waiter-assisted billing (BR-27 / BR-44):** Approved Option B. Waiter/Admin may request/generate a bill (`redeem_points=False` locked) **only** for waiter-assisted sessions where `placed_by_staff` is set on an order; normal phone sessions remain strictly owner-only per Blueprint Section 4.
- **Session expiry (BR-10 / BR-24):** Approved Option A. Follow BR-10 (close sessions with no non-cancelled order after 30 min) and BR-24 (expire unpaid takeaway sessions 15 min after first accepted order) literally.
- **Dependencies (Section 3.1):** Keep strictly to required Blueprint Section 3.1 dependencies in `venv/` + `requirements.txt`.
- **Static files storage:** Use `whitenoise.storage.CompressedStaticFilesStorage` with `WHITENOISE_USE_FINDERS = True`.
- **UI/UX Visual Direction:** Owner approved the **Stitch Minimalist Clean Surface** design direction using Blueprint Section 13 tokens (`#1F6F4A` Leaf, `#E3A21A` Turmeric, `#B3261E` Chilli, `#F3F5F4` Steel, `#17201C` Ink), self-hosted **Mukta** fonts, crisp SVG logo/icons (`static/img/dineiq-logo.svg`, zero emojis), and clean semantic HTML.

## Completed
- **Phase 0 (Setup):** Repo, `.env.example`, `venv/`, `requirements.txt`, Django 5.2 settings, docs.
- **Phase 1 (Models, Constraints, Migrations, Admin, `seed_demo`):** All 6 domain apps, DB constraints, admin inlines/no-delete staff, `tables/qr.py`, `seed_demo`, 8 tests passing.
- **Phase 2 (Staff Auth & Roles; Customer OTP):**
  - `accounts/services/otp.py`: forgiving 10-digit normalization, 6-digit CSPRNG OTP stored as HMAC-SHA256 hash in `DatabaseCache`, 5-min expiry, 3 wrong attempts lockout, 30s resend cooldown, 5/hr rate limit, `OTP_MODE=console` terminal output (never returned in HTTP response).
  - `accounts/services/auth.py` & `accounts/decorators.py`: session key rotation (`cycle_key`) on login, 30-day customer expiry, 12-hour staff expiry, `@customer_required` (with mandatory first-time name gate per BR-04), `@staff_role_required`, safe same-origin `next` redirect check, standard JSON error responses (`accounts/responses.py`).
  - Stitch-styled mobile-first templates (`landing.html`, `login.html`, `verify.html`, `name.html`, `staff_login.html`, `staff_portal.html`), self-hosted `Mukta` fonts (`static/fonts/`), `static/img/dineiq-logo.svg`, `static/css/dineiq.css`, `static/js/auth-otp.js`.
  - Tests: `tests/test_phase2_auth.py` (covering `T-01`, `BR-01`–`BR-04`, role 403/401, open-redirect guard) — full suite (14 tests) passing; verified at `360x800` in live browser.

## Pending
- Phase 3: Table & Takeaway QR entry (`/menu/<table_uuid>/`, `/takeaway/`), Dine-in vs Takeaway selection, Join Code & 5-try lockout, Staff Force-Close, 30-min idle expiry (`BR-05`–`BR-10`, `BR-21`, `T-02`, `T-17`).
- Phases 4–11 per Blueprint Section 14.

## Known Issues / Notes
- `OTP_MODE=console` is active for demo/testing; SMS gateway adapter can be wired behind `_deliver_otp()` in `accounts/services/otp.py` later without changing callers.
- `WeasyPrint` runtime GTK/Pango availability on Windows will be verified in Phase 7 (HTML fallback covers failures per BR-37).
