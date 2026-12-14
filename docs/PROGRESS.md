# DineIQ — Implementation Progress

**Current Phase:** Phase 1 (Models, Constraints, Migrations, Admin, `seed_demo`) — Completed
**Next Phase:** Phase 2 (Staff auth & roles; customer OTP) + UI/UX Design Plan — Awaiting owner approval

## Decisions Made
- **Waiter-assisted billing (BR-27 / BR-44):** Approved Option B. Waiter/Admin may request/generate a bill (`redeem_points=False` locked) **only** for waiter-assisted sessions where `placed_by_staff` is set on an order; normal phone sessions remain strictly owner-only per Blueprint Section 4.
- **Session expiry (BR-10 / BR-24):** Approved Option A. Follow BR-10 (close sessions with no non-cancelled order after 30 min) and BR-24 (expire unpaid takeaway sessions 15 min after first accepted order) literally.
- **Dependencies (Section 3.1):** Keep strictly to required Blueprint Section 3.1 dependencies in `venv/` + `requirements.txt`.
- **Static files storage:** Use `whitenoise.storage.CompressedStaticFilesStorage` with `WHITENOISE_USE_FINDERS = True` so WhiteNoise serves compressed assets without requiring a pre-built manifest during `manage.py test`.
- **Role-specific dashboards:** Django `/admin/` is kept for master CRUD per Section 8.5, while dedicated custom visual dashboards will be built for Kitchen (`/kitchen/`, Phase 5), Waiter (`/waiter/`, Phase 6), and Admin (`/dashboard/`, Phase 9 — including custom management views for menu, tables, QR codes, and staff).

## Completed
- **Phase 0 (Setup):** Repo, `.env.example`, `venv/`, `requirements.txt`, Django 5.2 settings, `AGENTS.md`, `GLOSSARY.md`, `docs/DineIQ_MASTER_BLUEPRINT.md`, `docs/VIVA.md`, `README.md`.
- **Phase 1 (Models, Constraints, Migrations, Admin, `seed_demo`):**
  - Enabled `AUTH_USER_MODEL = "accounts.StaffUser"` before generating initial migrations across `accounts`, `tables`, `menu`, `orders`, `complaints`, and `recommendations`.
  - Enforced DB-level `CheckConstraint` and `UniqueConstraint` rules (1 open session per table, 1 open session per customer owner, valid statuses/roles/food_type, `OrderItem` qty 1–20 and price > 0, `Feedback` rating 1–5 and OneToOne per `OrderItem`, `ItemCombination` `item_a_id < item_b_id`, `Bill` unique non-null `gateway_payment_id`).
  - Added Python + ORM validation in `MenuItemTag` (`tag.section == menu_item.category`) and 2 MB image validator on `MenuItem.image`.
  - Registered all models in Django Admin with inlines, search, and no-delete protection on `StaffUser` (deactivate only).
  - Implemented `tables/qr.py` and idempotent `python manage.py seed_demo` (1 admin, 1 waiter, 1 kitchen, 6 tables + QR PNGs, takeaway QR PNG, 4 categories, 20 items in `en` & `hi`, tags, 6 complaint categories including `Call Waiter`).
  - Added 8 model/constraint/admin/`seed_demo` tests in `tests/test_phase1_models.py` — all 8 passing.

## Pending
- Phase 2: Staff auth & role decorators + Customer OTP login + UI/UX Design Plan approval.
- Phases 3–11 per Blueprint Section 14.

## Known Issues / Notes
- `WeasyPrint` runtime GTK/Pango availability on Windows will be verified in Phase 7 (HTML fallback covers failures per BR-37).
