import json

from django.views.decorators.http import require_http_methods

from accounts.decorators import customer_required
from accounts.responses import json_error, json_ok
from menu.services.catalog import AssistantRateLimitError, search_assistant
from tables.services.sessions import get_participant_session


@customer_required(api=True)
@require_http_methods(["POST"])
def api_assistant_view(request):
    session, _ = get_participant_session(request, request.customer)
    if session is None:
        return json_error(
            "NO_ACTIVE_SESSION",
            "Start a dine-in or takeaway session first to search the menu.",
            status=409,
        )

    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return json_error("INVALID_JSON", "Invalid JSON payload.", status=400)
    if not isinstance(payload, dict):
        return json_error("INVALID_JSON", "JSON object required.", status=400)

    query = payload.get("query", "")
    lang = payload.get("lang") or request.session.get("menu_lang", "en")

    try:
        result = search_assistant(request.customer, query=str(query), lang=str(lang))
    except AssistantRateLimitError as exc:
        return json_error(exc.code, exc.message, status=exc.status)

    return json_ok(result)
