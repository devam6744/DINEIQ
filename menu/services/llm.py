import json
import logging
import urllib.error
import urllib.request

from django.conf import settings

logger = logging.getLogger(__name__)

LLM_TIMEOUT_SECONDS = 5
GEMINI_INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"


def _extract_model_json_text(payload: dict) -> str | None:
    for step in reversed(payload.get("steps") or []):
        if step.get("type") == "model_output":
            for part in step.get("content") or []:
                if part.get("type") == "text" and part.get("text"):
                    return str(part["text"])
    for out in reversed(payload.get("outputs") or []):
        if out.get("text"):
            return str(out["text"])
    return None


def query_llm_menu(query: str, available_catalog: list[dict], lang: str = "en") -> tuple[list[int], str] | None:
    """
    Ask optional Gemini Flash-Lite over Interactions API with a strict 5s timeout (BR-46).
    Sends NO customer personal data; returns (validated_item_ids, reply_text) or None on any error.
    """
    if not getattr(settings, "LLM_ENABLED", False):
        return None
    api_key = (getattr(settings, "LLM_API_KEY", "") or "").strip()
    if not api_key:
        return None

    model = (getattr(settings, "LLM_MODEL", "") or "").strip() or "gemini-3.5-flash-lite"

    compact_menu = [
        {
            "id": item["id"],
            "name": item["name"],
            "category": item["category_name"],
            "food_type": item["food_type"],
            "price_inr": item["price"],
            "tags": item["tags"],
            "desc": (item["description"] or "")[:120],
        }
        for item in available_catalog
    ]

    lang_note = "Reply briefly in Hindi or simple Hinglish." if lang == "hi" else "Reply in 1 short friendly English sentence."
    prompt = (
        "You are DineIQ's restaurant menu assistant. Select up to 6 matching dish IDs ONLY from the supplied menu JSON. "
        f"{lang_note} Never invent IDs or prices.\n"
        f"Available Menu: {json.dumps(compact_menu, ensure_ascii=False)}\n"
        f"Guest Request: {query}"
    )

    body = json.dumps(
        {
            "model": model,
            "input": prompt,
            "response_format": {
                "type": "text",
                "mime_type": "application/json",
                "schema": {
                    "type": "object",
                    "properties": {
                        "item_ids": {"type": "array", "items": {"type": "integer"}},
                        "reply": {"type": "string"},
                    },
                    "required": ["item_ids", "reply"],
                },
            },
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        GEMINI_INTERACTIONS_URL,
        data=body,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
            "Api-Revision": "2026-05-20",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=LLM_TIMEOUT_SECONDS) as resp:
            raw_payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        logger.warning("LLM assistant unavailable (%s); falling back to keywords.", type(exc).__name__)
        return None

    json_text = _extract_model_json_text(raw_payload)
    if not json_text:
        return None

    try:
        parsed = json.loads(json_text)
    except ValueError:
        return None

    raw_ids = parsed.get("item_ids")
    if not isinstance(raw_ids, list):
        return None

    allowed_ids = {item["id"] for item in available_catalog}
    validated_ids: list[int] = []
    seen: set[int] = set()
    for candidate in raw_ids:
        try:
            cid = int(candidate)
        except (TypeError, ValueError):
            continue
        if cid in allowed_ids and cid not in seen:
            validated_ids.append(cid)
            seen.add(cid)
        if len(validated_ids) >= 8:
            break

    reply = str(parsed.get("reply") or "").strip()[:280]
    return validated_ids, reply
