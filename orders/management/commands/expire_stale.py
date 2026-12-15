from django.core.management.base import BaseCommand

from orders.services.expiry import expire_stale


class Command(BaseCommand):
    help = "Close idle sessions (30 min) and expired unpaid takeaway sessions (15 min)."

    def handle(self, *args, **options):
        counts = expire_stale()
        self.stdout.write(
            f"Expired sessions — idle: {counts['idle_closed']}, takeaway: {counts['takeaway_expired']}"
        )
