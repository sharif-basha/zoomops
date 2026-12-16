"""Server-to-Server OAuth token handling with a per-account Redis lock."""
import requests

import frappe
from frappe.utils import add_to_date, now_datetime

from zoomops.exceptions import ZoomAuthError, ZoomTransientError
from zoomops.utils import get_cache, get_lock, site_key

TOKEN_URL = "https://zoom.us/oauth/token"


def _token_key(account):
    return site_key(f"token:{account}")


def invalidate_token(account):
    get_cache().delete_value(_token_key(account))


def get_access_token(account, force=False):
    cache = get_cache()
    if not force:
        token = cache.get_value(_token_key(account))
        if token:
            return token

    lock = get_lock(f"token-lock:{account}", timeout=30, blocking_timeout=20)
    if not lock.acquire():
        raise ZoomTransientError("Timed out waiting for another process to refresh the Zoom token")
    try:
        if not force:
            token = cache.get_value(_token_key(account))
            if token:
                return token
        data = fetch_s2s_token(account)
        expires_in = int(data.get("expires_in") or 3600)
        cache.set_value(_token_key(account), data["access_token"], expires_in_sec=max(expires_in - 300, 60))
        frappe.db.set_value(
            "Meeting Account",
            account,
            {
                "auth_status": "Active",
                "token_expires_at": add_to_date(now_datetime(), seconds=expires_in),
                "granted_scopes": (data.get("scope") or "").replace(" ", "\n"),
                "last_error": "",
            },
            update_modified=False,
        )
        return data["access_token"]
    finally:
        try:
            lock.release()
        except Exception:
            pass


def fetch_s2s_token(account):
    acc = frappe.get_doc("Meeting Account", account)
    if not acc.enabled:
        raise ZoomAuthError(f"Zoom account {account} is disabled")
    secret = acc.get_password("client_secret", raise_exception=False)
    if not (acc.zoom_account_id and acc.client_id and secret):
        raise ZoomAuthError(f"Zoom account {account} is missing Account ID, Client ID or Client Secret")

    try:
        resp = requests.post(
            TOKEN_URL,
            params={"grant_type": "account_credentials", "account_id": acc.zoom_account_id.strip()},
            auth=(acc.client_id.strip(), secret.strip()),
            timeout=(10, 30),
        )
    except requests.RequestException as e:
        raise ZoomTransientError(f"Could not reach Zoom to get a token: {e}")

    if resp.status_code >= 500:
        raise ZoomTransientError(f"Zoom token service error {resp.status_code}")
    if resp.status_code != 200:
        try:
            body = resp.json()
        except ValueError:
            body = {}
        reason = body.get("reason") or body.get("error_description") or body.get("error") or resp.text[:300]
        message = f"Zoom rejected the credentials for {account}: {reason}"
        frappe.db.set_value(
            "Meeting Account",
            account,
            {"auth_status": "Reauthorization Required", "last_error": message},
            update_modified=False,
        )
        raise ZoomAuthError(message, status=resp.status_code)
    return resp.json()
