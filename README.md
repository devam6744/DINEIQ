# DineIQ — AI-Driven Digital Dining System

QR-based restaurant ordering system built with Django 5.2 LTS, SQLite (WAL), server-rendered templates, and vanilla CSS/JS.

## Setup (Local Development)

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
# Edit .env and set a unique SECRET_KEY
```

After Phase 1 models and migrations are added:
```powershell
python manage.py migrate
python manage.py createcachetable
python manage.py seed_demo
python manage.py runserver 0.0.0.0:8000
```

## Documentation
- [Master Blueprint v2](docs/DineIQ_MASTER_BLUEPRINT.md)
- [Progress Log](docs/PROGRESS.md)
- [Domain Glossary](GLOSSARY.md)
- [Viva Notes](docs/VIVA.md)
