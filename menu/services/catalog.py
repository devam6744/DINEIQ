from collections import defaultdict
import re
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.templatetags.static import static
from django.utils import timezone

from menu.models import Category, MenuItem
from menu.services.llm import query_llm_menu
from orders.models import Feedback

ASSISTANT_RATE_LIMIT = 10
ASSISTANT_RATE_WINDOW_SECONDS = 60

DEFAULT_CATEGORY_IMAGES = {
    "starters": "img/dishes/starters.jpg",
    "main course": "img/dishes/mains.jpg",
    "breads & rice": "img/dishes/breads.jpg",
    "beverages & desserts": "img/dishes/beverages.jpg",
}

CATEGORY_HI_FALLBACK = {
    "starters": "स्टार्टर्स",
    "main course": "मुख्य व्यंजन",
    "breads & rice": "रोटी और चावल",
    "beverages & desserts": "पेय और मिठाई",
    "desserts": "मिठाई",
    "beverages": "पेय पदार्थ",
    "drinks": "पेय पदार्थ",
    "snacks": "स्नैक्स",
    "combos": "कॉम्बो",
    "thali": "थाली",
    "chinese": "चाइनीज़",
    "south indian": "साउथ इंडियन",
}

TAG_HI_FALLBACK = {
    "bestseller": "सबसे लोकप्रिय",
    "spicy": "तीखा",
    "chef special": "शेफ स्पेशल",
    "sweet": "मीठा",
    "refreshing": "ताज़गी भरा",
    "tandoori": "तंदूरी",
    "crispy": "कुरकुरा",
    "creamy": "क्रीमी",
    "healthy": "हेल्दी",
}


def get_category_display_name(category: Category, lang: str = "en") -> str:
    if lang == "hi":
        if getattr(category, "name_hi", "").strip():
            return category.name_hi.strip()
        return CATEGORY_HI_FALLBACK.get(category.name.strip().lower(), category.name)
    return category.name


def get_tag_display_name(tag_name: str, lang: str = "en") -> str:
    if lang == "hi":
        return TAG_HI_FALLBACK.get(tag_name.strip().lower(), tag_name)
    return tag_name


def _build_ratings_map(item_ids: list[int]) -> dict[int, dict]:
    if not item_ids:
        return {}
    feedbacks = (
        Feedback.objects.filter(order_item__menu_item_id__in=item_ids)
        .select_related("order_item__order__placed_by")
        .order_by("-created_at")
    )
    grouped: dict[int, list[Feedback]] = defaultdict(list)
    for fb in feedbacks:
        grouped[fb.order_item.menu_item_id].append(fb)

    result: dict[int, dict] = {}
    for mid, fb_list in grouped.items():
        count = len(fb_list)
        avg = round(sum(f.rating for f in fb_list) / count, 1)
        reviews = []
        for f in fb_list[:5]:
            author = (f.order_item.order.placed_by.name or "").strip().split(" ")[0] or "Guest"
            reviews.append(
                {
                    "author": author,
                    "rating": f.rating,
                    "comment": f.comment,
                    "created_at": f.created_at.strftime("%d %b %Y"),
                }
            )
        result[mid] = {"rating_avg": avg, "rating_count": count, "reviews": reviews}
    return result


class AssistantRateLimitError(Exception):
    def __init__(self, retry_after: int = 60):
        super().__init__("Too many assistant searches. Please wait a moment.")
        self.code = "RATE_LIMITED"
        self.message = f"Too many searches. Please try again in {retry_after} seconds."
        self.status = 429


def normalize_language(raw_lang: str | None) -> str:
    supported = {code for code, _ in getattr(settings, "LANGUAGES", [("en", "English"), ("hi", "Hindi")])}
    lang = (raw_lang or "en").strip().lower()
    return lang if lang in supported else "en"


def resolve_item_image_url(item: MenuItem) -> str:
    if item.image:
        return item.image.url
    cat_key = item.category.name.strip().lower()
    rel_path = DEFAULT_CATEGORY_IMAGES.get(cat_key, "img/dishes/mains.jpg")
    return static(rel_path)


def serialize_menu_item(item: MenuItem, lang: str = "en", ratings_map: dict[int, dict] | None = None) -> dict:
    translations = {t.language_code: t for t in item.translations.all()}
    chosen = translations.get(lang) or translations.get("en")
    name = chosen.name if chosen else f"Item #{item.pk}"
    description = chosen.description if chosen else ""
    tags = [get_tag_display_name(mt.tag.name, lang) for mt in item.item_tags.all()]
    addons = [
        {
            "id": a.pk,
            "name": (a.name_hi.strip() if lang == "hi" and a.name_hi.strip() else a.name),
            "price": f"{a.price:.2f}",
        }
        for a in item.addons.all()
        if a.is_available
    ]
    rating_info = (ratings_map or {}).get(item.pk, {"rating_avg": None, "rating_count": 0, "reviews": []})
    return {
        "id": item.pk,
        "category_id": item.category_id,
        "category_name": get_category_display_name(item.category, lang),
        "name": name,
        "description": description,
        "price": f"{item.price:.2f}",
        "food_type": item.food_type,
        "is_available": item.is_available,
        "image_url": resolve_item_image_url(item),
        "tags": tags,
        "addons": addons,
        "rating_avg": rating_info["rating_avg"],
        "rating_count": rating_info["rating_count"],
        "reviews": rating_info["reviews"],
    }


def get_menu_sections(lang: str = "en") -> list[dict]:
    lang = normalize_language(lang)
    categories = list(
        Category.objects.prefetch_related(
            "items__category",
            "items__translations",
            "items__item_tags__tag",
            "items__addons",
        ).order_by("id")
    )
    all_item_ids = [item.pk for cat in categories for item in cat.items.all()]
    ratings_map = _build_ratings_map(all_item_ids)

    sections = []
    for category in categories:
        serialized_items = [
            serialize_menu_item(item, lang=lang, ratings_map=ratings_map)
            for item in category.items.all()
        ]
        if serialized_items:
            sections.append(
                {
                    "id": category.pk,
                    "name": get_category_display_name(category, lang),
                    "items": serialized_items,
                }
            )
    return sections


def _check_assistant_rate_limit(customer_id: int) -> None:
    key = f"ai:rate:{customer_id}"
    now = timezone.now()
    record = cache.get(key)
    if record is None:
        window_end = now + timedelta(seconds=ASSISTANT_RATE_WINDOW_SECONDS)
        cache.set(
            key,
            {"count": 1, "window_end": window_end.isoformat()},
            timeout=ASSISTANT_RATE_WINDOW_SECONDS,
        )
        return

    from datetime import datetime

    window_end = datetime.fromisoformat(record["window_end"])
    if window_end <= now:
        window_end = now + timedelta(seconds=ASSISTANT_RATE_WINDOW_SECONDS)
        cache.set(
            key,
            {"count": 1, "window_end": window_end.isoformat()},
            timeout=ASSISTANT_RATE_WINDOW_SECONDS,
        )
        return

    if record["count"] >= ASSISTANT_RATE_LIMIT:
        retry_after = max(1, int((window_end - now).total_seconds()))
        raise AssistantRateLimitError(retry_after=retry_after)

    record["count"] += 1
    ttl = max(1, int((window_end - now).total_seconds()))
    cache.set(key, record, timeout=ttl)


MOOD_SYNONYMS = {
    "comfort": ["dal", "paneer", "rice", "biryani", "butter", "masala"],
    "tired": ["dal", "rice", "tea", "chai", "coffee", "lassi", "soup"],
    "light": ["salad", "soup", "lassi", "idli", "veg", "roti", "jeera"],
    "healthy": ["veg", "tikka", "dal", "salad", "grilled", "paneer"],
    "protein": ["paneer", "chicken", "egg", "dal", "tikka"],
    "gym": ["paneer", "chicken", "egg", "tikka", "dal"],
    "spicy": ["spicy", "tikka", "chilli", "masala", "mirch", "schezwan"],
    "teekha": ["spicy", "tikka", "chilli", "masala"],
    "sweet": ["sweet", "gulab", "jamun", "dessert", "kheer", "ice", "lassi"],
    "meetha": ["sweet", "gulab", "jamun", "dessert", "lassi"],
    "refreshing": ["lassi", "mint", "lime", "soda", "mojito", "cold", "drink"],
    "thanda": ["lassi", "cold", "ice", "mojito", "lime", "drink"],
    "celebration": ["biryani", "special", "platter", "paneer", "chicken", "dessert"],
    "hungry": ["biryani", "thali", "main", "butter", "naan", "paneer"],
}


def _keyword_search(available_items: list[MenuItem], raw_query: str, lang: str) -> dict:
    # Optional price ceiling hint like "under 200" or "below 150"
    max_price: Decimal | None = None
    price_match = re.search(r"\b(?:under|below|less than)\s+(\d{2,5})\b", raw_query.lower())
    if price_match:
        max_price = Decimal(price_match.group(1))
        cleaned = re.sub(r"\b(?:under|below|less than)\s+\d{2,5}\b", "", raw_query.lower()).strip()
    else:
        cleaned = raw_query.lower()

    raw_tokens = [tok for tok in re.findall(r"[\w\u0900-\u097F]+", cleaned) if tok not in {"food", "dish", "items", "item", "me", "i", "am", "feeling", "want", "something", "for"}]
    expanded_tokens: list[str] = list(raw_tokens)
    for tok in raw_tokens:
        if tok in MOOD_SYNONYMS:
            expanded_tokens.extend(MOOD_SYNONYMS[tok])
    tokens = list(dict.fromkeys(expanded_tokens))

    scored: list[tuple[int, dict]] = []
    for item in available_items:
        if max_price is not None and item.price > max_price:
            continue

        all_names = " ".join(t.name.lower() for t in item.translations.all())
        all_descs = " ".join(t.description.lower() for t in item.translations.all())
        tag_text = " ".join(mt.tag.name.lower() for mt in item.item_tags.all())
        cat_text = item.category.name.lower()
        food_text = item.food_type.replace("_", " ").lower()

        if not tokens and max_price is not None:
            scored.append((1, serialize_menu_item(item, lang=lang)))
            continue

        score = 0
        for tok in tokens:
            if tok in all_names:
                score += 5
            if tok in tag_text:
                score += 4
            if tok in cat_text:
                score += 3
            if tok in all_descs:
                score += 2
            if tok == food_text or (tok == "veg" and item.food_type == MenuItem.FoodType.VEG):
                score += 3
        if score > 0:
            scored.append((score, serialize_menu_item(item, lang=lang)))

    scored.sort(key=lambda pair: (-pair[0], Decimal(pair[1]["price"]), pair[1]["id"]))
    matches = [pair[1] for pair in scored[:8]]
    if matches:
        summary = (
            f"आपके मूड और पसंद के हिसाब से {len(matches)} बेहतरीन विकल्प मिले हैं।"
            if lang == "hi"
            else f"Here are {len(matches)} great fresh picks matched to what you're craving."
        )
    else:
        summary = (
            "कोई सटीक डिश नहीं मिली — 'paneer', 'spicy', 'comfort' या 'under 200' ट्राई करें।"
            if lang == "hi"
            else "No exact match found. Try 'comfort', 'high protein', 'spicy', 'sweet', or 'under 200'."
        )
    return {"source": "keyword", "summary": summary, "items": matches}


def search_assistant(customer, query: str, lang: str = "en") -> dict:
    """
    AI Dish Finder over available menu items only (BR-45, BR-46).
    Tries optional LLM first (5s timeout, zero personal data, server validates IDs),
    falling back seamlessly to keyword search on any error or empty valid match.
    """
    _check_assistant_rate_limit(customer.pk)
    lang = normalize_language(lang)
    raw_query = (query or "").strip()
    if not raw_query:
        return {"source": "keyword", "summary": "Type a dish, ingredient, or mood (e.g. spicy veg, under 200, sweet).", "items": []}

    available_items = list(
        MenuItem.objects.filter(is_available=True)
        .select_related("category")
        .prefetch_related("translations", "item_tags__tag", "addons")
    )
    ratings_map = _build_ratings_map([item.pk for item in available_items])

    serialized_by_id = {
        item.pk: serialize_menu_item(item, lang=lang, ratings_map=ratings_map)
        for item in available_items
    }
    llm_result = query_llm_menu(raw_query, list(serialized_by_id.values()), lang=lang)
    if llm_result is not None:
        valid_ids, reply = llm_result
        if valid_ids or reply:
            matches = [serialized_by_id[mid] for mid in valid_ids]
            return {
                "source": "llm",
                "summary": reply or f"AI picked {len(matches)} available dish(es) for you.",
                "items": matches,
            }

    return _keyword_search(available_items, raw_query, lang)
