from django.http import JsonResponse


def json_ok(data: dict | list | None = None, status: int = 200) -> JsonResponse:
    """Return Blueprint section 9 success JSON envelope."""
    return JsonResponse({"ok": True, "data": {} if data is None else data}, status=status)


def json_error(code: str, message: str, status: int = 400) -> JsonResponse:
    """Return Blueprint section 9 error JSON envelope."""
    return JsonResponse(
        {"ok": False, "error": {"code": code, "message": message}},
        status=status,
    )
