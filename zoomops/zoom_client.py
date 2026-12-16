"""The single gateway for every call to the Zoom REST API."""
import json
import time
from urllib.parse import quote

import requests

import frappe

from zoomops.auth import get_access_token, invalidate_token
from zoomops.exceptions import ZoomAPIError, ZoomRateLimited, ZoomTransientError
from zoomops.utils import redact

BASE_URL = "https://api.zoom.us/v2"


def _log_reads():
    try:
        return bool(frappe.db.get_single_value("ZoomOps Settings", "log_read_calls", cache=True))
    except Exception:
        return True


def encode_uuid(uuid):
    """Zoom requires UUIDs that start with '/' or contain '//' to be double-encoded."""
    uuid = str(uuid)
    if uuid.startswith("/") or "//" in uuid:
        return quote(quote(uuid, safe=""), safe="")
    return quote(uuid, safe="")


class ZoomClient:
    def __init__(self, account, actor=None, origin="System", correlation_id=None):
        self.account = account
        self.actor = actor or getattr(frappe.session, "user", None) or "Administrator"
        self.origin = origin
        self.correlation_id = correlation_id or frappe.generate_hash(length=12)

    # -- public helpers -------------------------------------------------
    def get(self, path, params=None):
        return self.request("GET", path, params=params)

    def post(self, path, json_body=None, params=None):
        return self.request("POST", path, params=params, json_body=json_body)

    def patch(self, path, json_body=None, params=None):
        return self.request("PATCH", path, params=params, json_body=json_body)

    def put(self, path, json_body=None, params=None):
        return self.request("PUT", path, params=params, json_body=json_body)

    def delete(self, path, params=None):
        return self.request("DELETE", path, params=params)

    def paginate(self, path, key, params=None, page_size=300, max_pages=200):
        params = dict(params or {})
        params["page_size"] = page_size
        for _ in range(max_pages):
            data = self.get(path, params=params) or {}
            for item in data.get(key) or []:
                yield item
            token = data.get("next_page_token")
            if not token:
                return
            params["next_page_token"] = token

    # -- core -----------------------------------------------------------
    def request(self, method, path, params=None, json_body=None):
        url = BASE_URL + path
        resp = None
        for attempt in range(2):
            token = get_access_token(self.account, force=attempt > 0)
            started = time.monotonic()
            try:
                resp = requests.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                    timeout=(10, 30),
                )
            except requests.RequestException as e:
                self._log(method, path, None, started, json_body, error=str(e))
                raise ZoomTransientError(f"Network error calling Zoom {method} {path}: {e}")
            self._log(method, path, resp, started, json_body)
            if resp.status_code == 401 and attempt == 0:
                invalidate_token(self.account)
                continue
            break

        status = resp.status_code
        body = self._json(resp)
        if status == 429:
            retry_after = resp.headers.get("Retry-After", "60")
            raise ZoomRateLimited(int(retry_after) if str(retry_after).isdigit() else 3600)
        if status >= 500:
            raise ZoomTransientError(f"Zoom server error {status} on {method} {path}", status=status)
        if status >= 400:
            message = body.get("message") if isinstance(body, dict) else None
            code = body.get("code") if isinstance(body, dict) else None
            raise ZoomAPIError(message or f"Zoom returned {status} for {method} {path}", status=status, code=code)
        return body if isinstance(body, dict) else {}

    @staticmethod
    def _json(resp):
        if resp is None or not resp.content:
            return {}
        try:
            return resp.json()
        except ValueError:
            return {"message": resp.text[:500]}

    def _log(self, method, path, resp, started, json_body, error=None):
        try:
            status = resp.status_code if resp is not None else 0
            if method == "GET" and 0 < status < 400 and not error and not _log_reads():
                return  # successful reads are not kept unless switched on (see ZoomOps Settings)
            body = self._json(resp) if resp is not None else {}
            log = frappe.get_doc(
                {
                    "doctype": "Meeting API Log",
                    "zoom_account": self.account,
                    "method": method,
                    "endpoint": path[:140],
                    "status_code": status,
                    "latency_ms": int((time.monotonic() - started) * 1000),
                    "origin": self.origin,
                    "actor": self.actor,
                    "correlation_id": self.correlation_id,
                    "rate_limit_remaining": resp.headers.get("X-RateLimit-Remaining") if resp is not None else None,
                    "rate_limit_type": resp.headers.get("X-RateLimit-Type") if resp is not None else None,
                    "zoom_error_code": str(body.get("code")) if status >= 400 and isinstance(body, dict) and body.get("code") else None,
                    "error": error or (body.get("message") if status >= 400 and isinstance(body, dict) else None),
                    "request_body": json.dumps(redact(json_body), indent=1) if json_body else None,
                }
            )
            log.insert(ignore_permissions=True)
        except Exception:
            # logging must never break the integration
            frappe.log_error(title="ZoomOps: could not write API log")
