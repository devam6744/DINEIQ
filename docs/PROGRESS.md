# DineIQ — Implementation Progress

**Current Phase:** Phase 0 (Setup) — Completed
**Next Phase:** Phase 1 (Models, Constraints, Migrations, Admin, `seed_demo`) — Awaiting owner approval

## Decisions Made
- **Waiter-assisted billing (BR-27 / BR-44):** Approved Option B. Waiter/Admin may request/generate a bill (`redeem_points=False` locked) **only** for waiter-assisted sessions where `placed_by_staff` is set on an order; normal phone sessions remain strictly owner-only per Blueprint Section 4.
- **Session expiry (BR-10 / BR-24):** Approved Option A. Follow BR-10 (close sessions with no non-cancelled order after 30 min) and BR-24 (expire unpaid takeaway sessions 15 min after first accepted order) literally.
- **Dependencies (Section 3.1):** Keep strictly to required Blueprint Section 3.1 dependencies in `venv/` + `requirements.txt`; no unnecessary dev packages installed.

## Completed
- **Phase 0 (Setup):**
  - Initialized git repository on `main` with remote `origin` (`https://github.com/devam6744/DINEIQ.git`).
  - Added `.gitignore`, `.env.example`, `AGENTS.md`, `docs/DineIQ_MASTER_BLUEPRINT.md`, `GLOSSARY.md`, `docs/VIVA.md`, `README.md`.
  - Created local `venv/` and installed pinned required dependencies (`requirements.txt`).
  - Created Django 5.2 project `config/` (`settings.py`, `urls.py`, `wsgi.py`, `asgi.py`) with `Asia/Kolkata` timezone, SQLite WAL + `IMMEDIATE` transaction mode, `DatabaseCache` configuration, `en`/`hi` language configuration, and WhiteNoise static file serving.
  - Note on `AUTH_USER_MODEL`: Intentionally deferred enabling `AUTH_USER_MODEL = "accounts.StaffUser"` until Phase 1 (before the first migration is generated or run), so no `auth.User` migration is ever applied.

## Pending
- Phase 1: `accounts`, `tables`, `menu`, `orders`, `complaints`, `recommendations` models, constraints, initial migrations (`AUTH_USER_MODEL = "accounts.StaffUser"`), Django admin, `seed_demo` command, and constraint tests.
- Phases 2–11 per Blueprint Section 14.

## Known Issues / Notes
- Check `WeasyPrint` runtime GTK/Pango availability on Windows during Phase 7; BR-37 HTML invoice fallback is built into the design.
- `Chart.js` will be vendored into `static/vendor/` when dashboard analytics (Phase 9) or static assets are wired up.
