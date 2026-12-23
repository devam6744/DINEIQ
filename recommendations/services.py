from collections import defaultdict

from django.db.models import Q

from menu.models import MenuItem
from menu.services.catalog import normalize_language, serialize_menu_item
from recommendations.models import ItemCombination


def get_recommendations_for_cart(
    cart_ids: list[int],
    *,
    lang: str = "en",
    limit: int = 3,
) -> list[dict]:
    """
    Return top-N available menu items that pair best with cart_ids and are not already in cart (BR-20).
    """
    lang = normalize_language(lang)
    excluded = {int(i) for i in cart_ids if str(i).isdigit()}
    scores: dict[int, int] = defaultdict(int)

    if excluded:
        combos = ItemCombination.objects.filter(
            Q(item_a_id__in=excluded) | Q(item_b_id__in=excluded)
        ).values_list("item_a_id", "item_b_id", "count")

        for a_id, b_id, count in combos:
            if a_id in excluded and b_id not in excluded:
                scores[b_id] += count
            elif b_id in excluded and a_id not in excluded:
                scores[a_id] += count

    ranked_ids = [
        item_id
        for item_id, _score in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    available_map = {
        item.pk: item
        for item in MenuItem.objects.select_related("category")
        .prefetch_related("translations", "item_tags__tag")
        .filter(is_available=True)
        .exclude(pk__in=excluded)
        .order_by("id")
    }

    chosen: list[dict] = []
    chosen_ids: set[int] = set()

    for item_id in ranked_ids:
        item = available_map.get(item_id)
        if item is None:
            continue
        data = serialize_menu_item(item, lang=lang)
        data["reason"] = "Frequently ordered together"
        chosen.append(data)
        chosen_ids.add(item.pk)
        if len(chosen) >= limit:
            return chosen

    # Top up cleanly with popular/bestseller dishes when pairing history is still sparse
    fallback_candidates = sorted(
        (it for pk, it in available_map.items() if pk not in chosen_ids),
        key=lambda it: (
            0
            if any(mt.tag.name in ("Bestseller", "Chef Special") for mt in it.item_tags.all())
            else 1,
            it.pk,
        ),
    )
    for item in fallback_candidates:
        data = serialize_menu_item(item, lang=lang)
        data["reason"] = "Popular guest pick"
        chosen.append(data)
        if len(chosen) >= limit:
            break

    return chosen
