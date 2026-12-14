from pathlib import Path

import qrcode
from django.conf import settings


def _qr_directory() -> Path:
    qr_dir = Path(settings.MEDIA_ROOT) / "qr"
    qr_dir.mkdir(parents=True, exist_ok=True)
    return qr_dir


def _save_qr_png(url: str, target_path: Path) -> Path:
    img = qrcode.make(url)
    img.save(target_path)
    return target_path


def generate_table_qr(table) -> Path:
    """Write QR PNG pointing to /menu/<table_uuid>/ using configured SITE_URL."""
    base_url = settings.SITE_URL.rstrip("/")
    url = f"{base_url}/menu/{table.id}/"
    return _save_qr_png(url, _qr_directory() / f"table_{table.table_number}.png")


def generate_takeaway_qr() -> Path:
    """Write QR PNG pointing to /takeaway/ using configured SITE_URL."""
    base_url = settings.SITE_URL.rstrip("/")
    url = f"{base_url}/takeaway/"
    return _save_qr_png(url, _qr_directory() / "takeaway.png")


def generate_all_qr_codes(tables=None) -> list[Path]:
    """Generate takeaway QR plus QR PNGs for all provided (or existing) tables."""
    from tables.models import Table

    paths = [generate_takeaway_qr()]
    table_qs = tables if tables is not None else Table.objects.all()
    for table in table_qs:
        paths.append(generate_table_qr(table))
    return paths
