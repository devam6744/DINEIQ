import hashlib
import hmac
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from accounts.models import Customer

logger = logging.getLogger(__name__)

OTP_EXPIRY_SECONDS = 300
OTP_MAX_ATTEMPTS = 3
OTP_RESEND_COOLDOWN_SECONDS = 30
OTP_HOURLY_LIMIT = 5
OTP_HOURLY_WINDOW_SECONDS = 3600


class OtpError(Exception):
    """Expected OTP validation or state error mapped to Blueprint JSON/UI error codes."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class OtpRateLimitError(OtpError):
    """Rate-limit error (resend cooldown or hourly cap) returning HTTP 429."""

    def __init__(self, code: str, message: str, retry_after: int = 0):
        super().__init__(code=code, message=message, status=429)
        self.retry_after = retry_after


@dataclass(frozen=True)
class OtpRequestResult:
    masked_phone: str
    expires_in_seconds: int
    cooldown_seconds: int


def normalize_phone(raw_phone: str) -> str:
    """Normalize forgiving user phone input into a strict 10-digit Indian mobile string."""
    digits = re.sub(r"\D", "", (raw_phone or "").strip())
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 10 or not digits.isdigit():
        raise OtpError(
            "INVALID_PHONE",
            "Enter a valid 10-digit mobile number.",
            status=400,
        )
    return digits


def mask_phone(phone: str) -> str:
    """Mask phone number for safe terminal/log display (section 11)."""
    return f"******{phone[-4:]}"


def _challenge_key(phone: str) -> str:
    return f"otp:challenge:{phone}"


def _cooldown_key(phone: str) -> str:
    return f"otp:cooldown:{phone}"


def _hourly_key(phone: str) -> str:
    return f"otp:hourly:{phone}"


def _hash_otp(phone: str, code: str, salt: str) -> str:
    secret = settings.SECRET_KEY.encode("utf-8")
    payload = f"{phone}:{salt}:{code}".encode("utf-8")
    return hmac.new(secret, payload, hashlib.sha256).hexdigest()


def _deliver_otp(phone: str, code: str, recipient_email: str = "") -> None:
    mode = getattr(settings, "OTP_MODE", "console").lower()
    if mode == "console":
        print(f"[DineIQ OTP] Phone: {mask_phone(phone)} | Code: {code} (valid 5 min)")
        return
    if mode == "demo" and settings.DEBUG:
        print(f"[DineIQ OTP DEMO] Phone: {mask_phone(phone)} | Code: {code} (valid 5 min)")
        return
    if mode == "smtp":
        host_user = (getattr(settings, "EMAIL_HOST_USER", "") or "").strip()
        target_email = (recipient_email or host_user).strip()
        if not host_user or not target_email:
            logger.warning("OTP_MODE=smtp configured without EMAIL_HOST_USER/recipient.")
            raise OtpError(
                "OTP_DELIVERY_UNAVAILABLE",
                "SMTP OTP is in standby and not yet configured.",
                status=503,
            )
        from django.core.mail import send_mail

        send_mail(
            subject="Your DineIQ Verification Code",
            message=f"Your DineIQ OTP for {mask_phone(phone)} is: {code} (valid for 5 minutes).",
            from_email=getattr(settings, "DEFAULT_FROM_EMAIL", host_user),
            recipient_list=[target_email],
            fail_silently=False,
        )
        return
    logger.warning("Unsupported OTP_MODE=%s configured; OTP not dispatched.", mode)
    raise OtpError(
        "OTP_DELIVERY_UNAVAILABLE",
        "OTP service is temporarily unavailable. Please try again shortly.",
        status=503,
    )


def request_otp(raw_phone: str) -> OtpRequestResult:
    """Generate and dispatch a 6-digit OTP subject to cooldown and hourly limits (BR-02)."""
    phone = normalize_phone(raw_phone)
    now = timezone.now()

    cooldown_until_iso = cache.get(_cooldown_key(phone))
    if cooldown_until_iso:
        cooldown_until = datetime.fromisoformat(cooldown_until_iso)
        remaining = max(1, int((cooldown_until - now).total_seconds()))
        if cooldown_until > now:
            raise OtpRateLimitError(
                "RESEND_COOLDOWN",
                f"Please wait {remaining} seconds before requesting another OTP.",
                retry_after=remaining,
            )

    hourly_data = cache.get(_hourly_key(phone))
    if hourly_data:
        window_end = datetime.fromisoformat(hourly_data["window_end"])
        if window_end > now and hourly_data["count"] >= OTP_HOURLY_LIMIT:
            raise OtpRateLimitError(
                "HOURLY_LIMIT",
                "Too many OTP requests for this number. Please try again after an hour.",
                retry_after=max(1, int((window_end - now).total_seconds())),
            )
        if window_end <= now:
            hourly_data = None

    mode = getattr(settings, "OTP_MODE", "console").lower()
    if mode == "demo" and settings.DEBUG:
        code = "123456"
    else:
        code = f"{secrets.randbelow(1_000_000):06d}"
    salt = secrets.token_hex(16)
    expires_at = now + timedelta(seconds=OTP_EXPIRY_SECONDS)
    cooldown_until = now + timedelta(seconds=OTP_RESEND_COOLDOWN_SECONDS)

    challenge = {
        "salt": salt,
        "code_hash": _hash_otp(phone, code, salt),
        "attempts": 0,
        "expires_at": expires_at.isoformat(),
    }
    cache.set(_challenge_key(phone), challenge, timeout=OTP_EXPIRY_SECONDS + 60)
    cache.set(_cooldown_key(phone), cooldown_until.isoformat(), timeout=OTP_RESEND_COOLDOWN_SECONDS + 5)

    if hourly_data is None:
        window_end = now + timedelta(seconds=OTP_HOURLY_WINDOW_SECONDS)
        hourly_data = {"count": 1, "window_end": window_end.isoformat()}
        ttl = OTP_HOURLY_WINDOW_SECONDS
    else:
        hourly_data["count"] += 1
        window_end = datetime.fromisoformat(hourly_data["window_end"])
        ttl = max(1, int((window_end - now).total_seconds()))
    cache.set(_hourly_key(phone), hourly_data, timeout=ttl)

    _deliver_otp(phone, code)

    return OtpRequestResult(
        masked_phone=mask_phone(phone),
        expires_in_seconds=OTP_EXPIRY_SECONDS,
        cooldown_seconds=OTP_RESEND_COOLDOWN_SECONDS,
    )


def get_resend_cooldown_remaining(raw_phone: str) -> int:
    """Return remaining seconds before another OTP can be requested for this phone."""
    try:
        phone = normalize_phone(raw_phone)
    except OtpError:
        return 0
    cooldown_until_iso = cache.get(_cooldown_key(phone))
    if not cooldown_until_iso:
        return 0
    remaining = int((datetime.fromisoformat(cooldown_until_iso) - timezone.now()).total_seconds())
    return max(0, remaining)


def verify_otp(raw_phone: str, raw_code: str) -> tuple[Customer, bool]:
    """Verify a 6-digit OTP and return (Customer, created), enforcing expiry and 3-attempt limit."""
    phone = normalize_phone(raw_phone)
    code = re.sub(r"\s+", "", (raw_code or "").strip())
    if not re.fullmatch(r"\d{6}", code):
        raise OtpError("INVALID_OTP_FORMAT", "Enter the 6-digit code sent to you.", status=400)

    key = _challenge_key(phone)
    challenge = cache.get(key)
    if not challenge:
        raise OtpError("OTP_EXPIRED", "OTP expired or not requested. Please request a new OTP.", status=400)

    now = timezone.now()
    expires_at = datetime.fromisoformat(challenge["expires_at"])
    if now > expires_at:
        cache.delete(key)
        raise OtpError("OTP_EXPIRED", "This OTP has expired. Please request a new one.", status=400)

    expected_hash = _hash_otp(phone, code, challenge["salt"])
    if not hmac.compare_digest(expected_hash, challenge["code_hash"]):
        attempts = challenge["attempts"] + 1
        if attempts >= OTP_MAX_ATTEMPTS:
            cache.delete(key)
            raise OtpError(
                "OTP_LOCKED",
                "Too many wrong OTP attempts. Please request a new OTP.",
                status=400,
            )
        challenge["attempts"] = attempts
        remaining_ttl = max(1, int((expires_at - now).total_seconds()))
        cache.set(key, challenge, timeout=remaining_ttl)
        left = OTP_MAX_ATTEMPTS - attempts
        raise OtpError(
            "OTP_INVALID",
            f"Incorrect OTP. {left} attempt{'s' if left > 1 else ''} remaining.",
            status=400,
        )

    cache.delete(key)
    cache.delete(_cooldown_key(phone))
    customer, created = Customer.objects.get_or_create(phone_number=phone)
    return customer, created
