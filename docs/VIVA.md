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
