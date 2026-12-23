from django.core.management.base import BaseCommand

from dashboard.services import refresh_bestsellers


class Command(BaseCommand):
    help = "Recompute top 5 Bestseller tags per category over the last 30 days of paid orders (BR-48)."

    def handle(self, *args, **options):
        result = refresh_bestsellers(days=30)
        self.stdout.write(
            self.style.SUCCESS(
                f"Bestseller tags refreshed: {result['tagged_count']} items across {result['categories_updated']} categories."
            )
        )
