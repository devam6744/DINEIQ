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



