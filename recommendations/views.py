from django.views.decorators.http import require_http_methods

from accounts.decorators import customer_required
from accounts.responses import json_ok
from recommendations.services import get_recommendations_for_cart


@customer_required(api=True)
@require_http_methods(["GET"])
def api_recommendations_view(request):
    raw_ids = (request.GET.get("cart_ids") or "").strip()
    cart_ids = [
        int(tok)
        for tok in raw_ids.split(",")
        if tok.strip().isdigit()
    ]
    lang = str(request.GET.get("lang") or request.session.get("menu_lang", "en"))
    recs = get_recommendations_for_cart(cart_ids, lang=lang, limit=3)
    return json_ok({"recommendations": recs})
