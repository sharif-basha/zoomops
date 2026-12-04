import hashlib
import json
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import frappe
from frappe.utils import get_datetime, get_system_timezone

SENSITIVE_KEYS = {
    "authorization",
    "access_token",
    "refresh_token",
    "client_secret",
    "password",
    "passcode",
    "start_url",
    "h323_password",
    "pstn_password",
    "encrypted_password",
    "webhook_secret_token",
}


def get_cache():
    """frappe.cache is a function in v15 and an object in later versions."""
    cache = frappe.cache
    return cache() if callable(cache) else cache


def site_key(key):
    return f"{frappe.local.site}:zoomops:{key}"


def get_lock(key, timeout=60, blocking_timeout=30):
    return get_cache().lock(site_key(key), timeout=timeout, blocking_timeout=blocking_timeout)


_TZ_CACHE = {}


def system_tz():
    """The site's time zone. Uses zoneinfo, or pytz (bundled with Frappe) when the
    server has no time zone database installed."""
    name = (get_system_timezone() or "UTC").strip()
    if name in _TZ_CACHE:
        return _TZ_CACHE[name]
    tz = None
    try:
        tz = ZoneInfo(name)
    except Exception:
        try:
            import pytz

            tz = pytz.timezone(name)
        except Exception:
            frappe.throw(
                f"Time zone '{name}' is not recognised on this server. Set System Settings → Time Zone "
                "to a valid name such as Asia/Kolkata, or install the time zone database "
                "(pip install tzdata in the bench env, or apt install tzdata)."
            )
    _TZ_CACHE[name] = tz
    return tz


def _localize(naive):
    tz = system_tz()
    if hasattr(tz, "localize"):  # pytz
        return tz.localize(naive)
    return naive.replace(tzinfo=tz)


def to_zoom_time(value):
    """Naive system-time datetime -> Zoom UTC string (2026-12-03T10:00:00Z)."""
    if not value:
        return None
    dt = get_datetime(value)
    if dt.tzinfo is None:
        dt = _localize(dt)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_zoom_time(value):
    """Zoom time string -> naive datetime in the site's system time zone."""
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(system_tz()).replace(tzinfo=None, microsecond=0)


def normalize_zoom_time(value):
    return to_zoom_time(from_zoom_time(value)) if value else None


def epoch_seconds(value):
    """Zoom timestamps arrive as epoch seconds or milliseconds."""
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return 0
    return number / 1000 if number > 10**12 else number


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def sha256(text):
    if isinstance(text, str):
        text = text.encode()
    return hashlib.sha256(text).hexdigest()


def redact(obj):
    if isinstance(obj, dict):
        return {k: ("***" if str(k).lower() in SENSITIVE_KEYS else redact(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    return obj


def normalize_emails(value):
    if not value:
        return ""
    parts = [p.strip().lower() for p in re.split(r"[;,\s]+", str(value)) if p.strip()]
    return ";".join(sorted(set(parts)))


def participant_identity(row):
    """Stable identity for de-duplicating a person across join/leave sessions."""
    for key in ("user_email", "registrant_id", "participant_user_id", "display_name"):
        val = (row.get(key) or "").strip().lower()
        if val:
            return f"{key}:{val}"
    return f"session:{row.get('name')}"


def internal_domains():
    raw = frappe.db.get_single_value("ZoomOps Settings", "internal_domains") or ""
    return {d.strip().lower().lstrip("@") for d in raw.splitlines() if d.strip()}


def is_internal_email(email, domains=None):
    if not email or "@" not in email:
        return False
    domains = internal_domains() if domains is None else domains
    return email.split("@", 1)[1].lower() in domains


def user_for_email(email):
    if not email:
        return None
    return frappe.db.get_value("User", {"email": email, "enabled": 1}, "name")


def json_loads(value, default=None):
    if not value:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default
