from django.db import models


class ItemCombination(models.Model):
    """Co-occurrence counter between two menu items (always stored with item_a_id < item_b_id)."""

    item_a = models.ForeignKey(
        "menu.MenuItem",
        on_delete=models.CASCADE,
        related_name="combinations_as_a",
    )
    item_b = models.ForeignKey(
        "menu.MenuItem",
        on_delete=models.CASCADE,
        related_name="combinations_as_b",
    )
    count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-count"]
        constraints = [
            models.UniqueConstraint(
                fields=["item_a", "item_b"],
                name="uniq_item_combination_pair",
            ),
            models.CheckConstraint(
                condition=models.Q(item_a_id__lt=models.F("item_b_id")),
                name="chk_item_combination_ordered",
            ),
        ]

    def __str__(self) -> str:
        return f"({self.item_a_id}, {self.item_b_id}): {self.count}"
