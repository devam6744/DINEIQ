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

