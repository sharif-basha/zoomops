"""Google Meet connector.

One Meeting Account per Google Workspace domain, connected with a service account that has
domain-wide delegation. The service account acts as:
  - the domain admin, to read the user directory (Meeting Hosts);
  - each host, to manage Meet meetings as Google Calendar events in the host's own calendar,
    and to read the host's Meet conference records (runs, attendance, recordings).

Only hosts with "Manage This User's Meetings" ticked are read, so ZoomOps never reads every
calendar in the domain. Creating a meeting for a host in ZoomOps ticks it automatically.

What maps to what:
  Online Meeting   <- Calendar event with a Meet conference (zoom_meeting_id = event id,
                      meeting_code = Meet code, join_url = Meet link)
  Meeting Instance <- Meet conference record (zoom_uuid = conferenceRecords/...)
  Participant Session <- participant session of a conference record
  Meeting Recording <- conference recording (Drive file) and transcript (Google Doc)
"""
import json
import time
from datetime import datetime, timedelta, timezone

import requests

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, get_datetime, now_datetime

from zoomops.audit import write_audit
from zoomops.exceptions import ZoomAPIError, ZoomAuthError, ZoomError, ZoomRateLimited, ZoomTransientError
from zoomops.utils import (canonical_json, from_zoom_time, get_cache, get_lock, internal_domains,
                           is_internal_email, json_loads, redact, sha256, to_zoom_time, user_for_email)

GOOGLE = "Google Meet"
TOKEN_URL = "https://oauth2.googleapis.com/token"
DIRECTORY = "https://www.googleapis.com/auth/admin.directory.user.readonly"
CALENDAR = "https://www.googleapis.com/auth/calendar.events"
MEET = "https://www.googleapis.com/auth/meetings.space.readonly"
DRIVE = "https://www.googleapis.com/auth/drive.readonly"
SCOPES = [DIRECTORY, CALENDAR, MEET, DRIVE]

CAL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
MEET_API = "https://meet.googleapis.com/v2"
DRIVE_API = "https://www.googleapis.com/drive/v3/files"
DIRECTORY_API = "https://admin.googleapis.com/admin/directory/v1/users"

SYNC_PAST_DAYS = 2
SYNC_FUTURE_DAYS = 90
SKIP_STATES = ("Pending", "Failed", "Conflict", "Deleted", "Deleted Remotely", "Completed")
WEEKDAYS = ["SU", "MO", "TU", "WE", "TH", "FR", "SA"]  # ZoomOps weekly_days: 1=Sun … 7=Sat
FREQ = {"Daily": "DAILY", "Weekly": "WEEKLY", "Monthly": "MONTHLY"}
FREQ_REV = {v: k for k, v in FREQ.items()}


def is_google(account):
    return bool(account) and frappe.db.get_value("Meeting Account", account, "platform", cache=True) == GOOGLE


def is_google_doc(doc):
    return is_google(doc.get("zoom_account"))


# ---------------------------------------------------------------------------- client
def _key(account):
    from frappe.utils.password import get_decrypted_password

    raw = get_decrypted_password("Meeting Account", account, "google_key_json", raise_exception=False)
    if not raw:
        raise ZoomAuthError(_("No service account key saved for {0}.").format(account))
    return json.loads(raw)


def invalidate(account):
    try:
        get_cache().delete_keys(f"zoomops:gtoken:{account}:")
    except Exception:
        pass


class GoogleClient:
    """Calls Google APIs as `subject` (a user in the account's domain) and logs to Meeting API Log."""

    def __init__(self, account, subject, origin="System", actor=None):
        self.account = account
        self.subject = subject
        self.origin = origin
        self.actor = actor or getattr(frappe.session, "user", None) or "Administrator"
        self.correlation_id = frappe.generate_hash(length=12)

    # -- tokens ---------------------------------------------------------
    def token(self, scope, force=False):
        cache_key = f"zoomops:gtoken:{self.account}:{self.subject}:{sha256(scope)[:12]}"
        cache = get_cache()
        if not force:
            cached = cache.get_value(cache_key)
            if cached:
                return cached
        import jwt  # PyJWT, a Frappe dependency

        key = _key(self.account)
        now = int(time.time())
        assertion = jwt.encode(
            {"iss": key["client_email"], "sub": self.subject, "scope": scope, "aud": TOKEN_URL,
             "iat": now, "exp": now + 3600},
            key["private_key"], algorithm="RS256",
        )
        started = time.monotonic()
        try:
            resp = requests.post(TOKEN_URL, data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                                  "assertion": assertion}, timeout=20)
        except requests.RequestException as e:
            raise ZoomTransientError(_("Could not reach Google to get a token: {0}").format(e))
        body = _json(resp)
        if resp.status_code != 200:
            self._log("POST", f"oauth2/token ({scope.rsplit('/', 1)[-1]} as {self.subject})", resp, started, None)
            detail = body.get("error_description") or body.get("error") or resp.text[:200]
            raise ZoomAuthError(
                _("Google refused a token for {0} with scope {1}: {2}. Check that domain-wide delegation for "
                  "the service account's Client ID includes this scope (Admin console → Security → API controls), "
                  "and that the user exists in the domain.").format(self.subject, scope, detail),
                status=resp.status_code)
        token = body["access_token"]
        cache.set_value(cache_key, token, expires_in_sec=max(int(body.get("expires_in", 3600)) - 300, 60))
        return token

    def auth_header(self, scope):
        return {"Authorization": f"Bearer {self.token(scope)}"}

    # -- requests -------------------------------------------------------
    def request(self, method, url, scope, params=None, json_body=None):
        last = None
        for attempt in range(3):
            started = time.monotonic()
            try:
                resp = requests.request(method, url, params=params, json=json_body,
                                        headers=self.auth_header(scope) if attempt == 0 else
                                        {"Authorization": f"Bearer {self.token(scope, force=last == 401)}"},
                                        timeout=30)
            except requests.RequestException as e:
                self._log(method, url, None, started, json_body, error=str(e))
                if attempt == 2:
                    raise ZoomTransientError(_("Could not reach Google: {0}").format(e))
                time.sleep(2 ** attempt)
                continue
            self._log(method, url, resp, started, json_body)
            if resp.status_code == 401 and attempt == 0:
                last = 401
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt == 2:
                    if resp.status_code == 429:
                        raise ZoomRateLimited(cint(resp.headers.get("Retry-After")) or 60)
                    raise ZoomTransientError(_("Google error {0}").format(resp.status_code), status=resp.status_code)
                time.sleep(2 ** attempt)
                continue
            if resp.status_code >= 400:
                body = _json(resp)
                err = body.get("error") if isinstance(body.get("error"), dict) else {}
                message = err.get("message") or body.get("error_description") or resp.text[:300]
                status = 404 if resp.status_code == 410 else resp.status_code  # 410 Gone = deleted
                raise ZoomAPIError(_("Google: {0}").format(message), status=status, code=err.get("status"))
            return _json(resp) if resp.content else {}
        raise ZoomTransientError(_("Google request failed"))

    def get(self, url, scope, params=None):
        return self.request("GET", url, scope, params=params)

    def paginate(self, url, scope, key, params=None, page_param="pageToken", max_pages=50):
        params = dict(params or {})
        for _page in range(max_pages):
            data = self.get(url, scope, params=params)
            yield from data.get(key) or []
            token = data.get("nextPageToken")
            if not token:
                return
            params[page_param] = token

    def _log(self, method, url, resp, started, json_body, error=None):
        from zoomops.zoom_client import _log_reads

        try:
            status = resp.status_code if resp is not None else 0
            if method == "GET" and 0 < status < 400 and not error and not _log_reads():
                return
            body = _json(resp) if resp is not None else {}
            err = body.get("error") if isinstance(body, dict) else None
            message = (err.get("message") if isinstance(err, dict) else err) if status >= 400 else None
            frappe.get_doc({
                "doctype": "Meeting API Log",
                "zoom_account": self.account,
                "method": method,
                "endpoint": url.replace("https://", "")[:140],
                "status_code": status,
                "latency_ms": int((time.monotonic() - started) * 1000),
                "origin": self.origin,
                "actor": self.actor,
                "correlation_id": self.correlation_id,
                "zoom_error_code": (err.get("status") if isinstance(err, dict) else None) if status >= 400 else None,
                "error": error or message,
                "request_body": json.dumps(redact(json_body), indent=1) if json_body else None,
            }).insert(ignore_permissions=True)
        except Exception:
            frappe.log_error(title="ZoomOps: could not write API log")


def _json(resp):
    try:
        return resp.json()
    except ValueError:
        return {}


def admin_client(account, origin="System"):
    return GoogleClient(account, frappe.db.get_value("Meeting Account", account, "google_admin_email"), origin=origin)


def host_client(host, origin="System"):
    row = frappe.db.get_value("Meeting Host", host, ["zoom_account", "email"], as_dict=True)
    if not row or not row.email:
        raise ZoomAPIError(_("Host {0} has no email address.").format(host))
    return GoogleClient(row.zoom_account, row.email, origin=origin)


# ---------------------------------------------------------------------------- hosts
def sync_hosts(account, client=None):
    from zoomops.meetings import upsert_host

    client = client or admin_client(account)
    domain = frappe.db.get_value("Meeting Account", account, "google_domain")
    hosts = []
    for u in client.paginate(DIRECTORY_API, DIRECTORY, "users",
                             params={"domain": domain, "maxResults": 500, "orderBy": "email", "projection": "basic"}):
        if u.get("archived"):
            continue
        name = u.get("name") or {}
        host = upsert_host(account, {
            "id": u.get("id"), "email": (u.get("primaryEmail") or "").lower(),
            "first_name": name.get("givenName"), "last_name": name.get("familyName"),
            "display_name": name.get("fullName"),
            "type": 2,  # every active Workspace user can host Meet: treated as licensed
            "status": "suspended" if u.get("suspended") else "active",
        })
        if host:
            hosts.append(host)
    frappe.db.set_value("Meeting Account", account, "licensed_hosts", len(hosts), update_modified=False)
    return hosts


def test_connection(account):
    """Directory as the admin, then Calendar and Meet as one managed (or the admin) user."""
    invalidate(account)
    client = admin_client(account, origin="Desk")
    hosts = sync_hosts(account, client)
    warnings = []
    probe = frappe.db.get_value("Meeting Host", {"zoom_account": account, "manage_meetings": 1}, "email") \
        or client.subject
    probe_client = GoogleClient(account, probe, origin="Desk")
    for label, url, scope, params in (
        ("Calendar", CAL, CALENDAR, {"maxResults": 1}),
        ("Meet", f"{MEET_API}/conferenceRecords", MEET, {"pageSize": 1}),
        ("Drive (recordings)", DRIVE_API, DRIVE, {"pageSize": 1, "fields": "files(id)"}),
    ):
        try:
            probe_client.get(url, scope, params=params)
        except ZoomError as e:
            warnings.append(_("{0} as {1}: {2}").format(label, probe, getattr(e, "message", str(e))))
    status = "Active" if not any("Calendar" in w for w in warnings) else "Reauthorization Required"
    frappe.db.set_value("Meeting Account", account, {"auth_status": status, "last_error": "\n".join(warnings)[:1000]},
                        update_modified=False)
    write_audit("Account Connection Tested", "Meeting Account", account, account,
                after={"hosts": len(hosts), "warnings": warnings})
    frappe.db.commit()
    return {"hosts": len(hosts), "licensed_hosts": len(hosts), "warnings": warnings}


# ---------------------------------------------------------------------------- mapping
def _utc(value):
    """Google RFC3339 (any offset) or a ZoomOps datetime -> '2026-12-20T04:30:00Z'."""
    return to_zoom_time(from_zoom_time(value)) if value else None


def _rfc3339(dt):
    return get_datetime(dt).replace(microsecond=0).isoformat() if dt else None


def rrule_from_doc(doc):
    if doc.meeting_type != "Recurring (Fixed Time)" or not doc.recurrence_type:
        return ""
    parts = [f"FREQ={FREQ[doc.recurrence_type]}", f"INTERVAL={max(cint(doc.repeat_interval), 1)}"]
    if doc.recurrence_type == "Weekly" and doc.weekly_days:
        days = [WEEKDAYS[int(d) - 1] for d in str(doc.weekly_days).replace(" ", "").split(",") if d.isdigit() and 1 <= int(d) <= 7]
        if days:
            parts.append("BYDAY=" + ",".join(days))
    if doc.recurrence_type == "Monthly" and cint(doc.monthly_day):
        parts.append(f"BYMONTHDAY={cint(doc.monthly_day)}")
    if cint(doc.end_times):
        parts.append(f"COUNT={cint(doc.end_times)}")
    elif doc.end_date_time:
        parts.append("UNTIL=" + _utc(doc.end_date_time).replace("-", "").replace(":", ""))
    return "RRULE:" + ";".join(parts)


def recurrence_to_fields(rules):
    rule = next((r for r in (rules or []) if r.startswith("RRULE:")), None)
    if not rule:
        return {"meeting_type": "Scheduled"}
    kv = dict(p.split("=", 1) for p in rule[6:].split(";") if "=" in p)
    out = {"meeting_type": "Recurring (Fixed Time)", "recurrence_type": FREQ_REV.get(kv.get("FREQ"), "Daily"),
           "repeat_interval": cint(kv.get("INTERVAL") or 1), "weekly_days": None, "monthly_day": None,
           "end_times": cint(kv.get("COUNT")) or None, "end_date_time": None}
    if kv.get("BYDAY"):
        out["weekly_days"] = ",".join(str(WEEKDAYS.index(d[-2:]) + 1) for d in kv["BYDAY"].split(",") if d[-2:] in WEEKDAYS)
    if kv.get("BYMONTHDAY"):
        out["monthly_day"] = cint(kv["BYMONTHDAY"].split(",")[0])
    if kv.get("UNTIL"):
        u = kv["UNTIL"]
        try:
            out["end_date_time"] = from_zoom_time(datetime.strptime(u[:15], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
                                                  if "T" in u else datetime.strptime(u[:8], "%Y%m%d").replace(tzinfo=timezone.utc))
        except ValueError:
            pass
    return out


def _invitees(attendees, organizer_email=None):
    rows = []
    for a in attendees or []:
        email = (a.get("email") or "").lower()
        if not email or a.get("resource") or a.get("organizer") or email == (organizer_email or "").lower():
            continue
        rows.append({"email": email, "optional": 1 if a.get("optional") else 0})
    return sorted(rows, key=lambda r: r["email"])


def remote_canonical(event):
    start, end = event.get("start") or {}, event.get("end") or {}
    s, e = from_zoom_time(start.get("dateTime")), from_zoom_time(end.get("dateTime"))
    return {
        "topic": (event.get("summary") or "").strip(),
        "start_time": _utc(start.get("dateTime")),
        "duration": int((e - s).total_seconds() // 60) if s and e else 0,
        "timezone": start.get("timeZone") or "",
        "agenda": (event.get("description") or "").strip(),
        "invitees": _invitees(event.get("attendees"), (event.get("organizer") or {}).get("email")),
        "recurrence": next((r for r in (event.get("recurrence") or []) if r.startswith("RRULE:")), ""),
    }


def local_canonical(doc):
    host_email = (frappe.db.get_value("Meeting Host", doc.host, "email") or "").lower()
    return {
        "topic": (doc.topic or "").strip(),
        "start_time": to_zoom_time(doc.start_time),
        "duration": cint(doc.duration),
        "timezone": doc.timezone or "",
        "agenda": (doc.agenda or "").strip(),
        "invitees": sorted(({"email": (r.email or "").strip().lower(), "optional": cint(r.optional)}
                            for r in (doc.get("invitees") or []) if r.email and r.email.strip().lower() != host_email),
                           key=lambda r: r["email"]),
        "recurrence": rrule_from_doc(doc),
    }


def to_event(flat, doc, keys=None):
    """Calendar event body (or the subset for `keys`) from canonical values."""
    keys = set(keys or flat.keys())
    body = {}
    tz = flat.get("timezone") or doc.timezone or "UTC"
    if keys & {"topic"}:
        body["summary"] = flat["topic"]
    if keys & {"agenda"}:
        body["description"] = flat["agenda"]
    if keys & {"start_time", "duration", "timezone"}:
        start = from_zoom_time(flat["start_time"])
        body["start"] = {"dateTime": _rfc3339(_in_tz(start, tz)), "timeZone": tz}
        body["end"] = {"dateTime": _rfc3339(_in_tz(add_to_date(start, minutes=cint(flat["duration"])), tz)), "timeZone": tz}
    if keys & {"invitees"}:
        names = {(r.email or "").strip().lower(): r.full_name for r in (doc.get("invitees") or [])}
        body["attendees"] = [{"email": r["email"], "optional": bool(r["optional"]),
                              **({"displayName": names[r["email"]]} if names.get(r["email"]) else {})}
                             for r in flat["invitees"]]
    if keys & {"recurrence"}:
        body["recurrence"] = [flat["recurrence"]] if flat["recurrence"] else []
    return body


def _in_tz(naive_system_dt, tz):
    """System-time naive datetime -> aware datetime in `tz` (Calendar keeps the meeting's own zone)."""
    from zoomops.utils import _localize

    aware = _localize(get_datetime(naive_system_dt))
    try:
        from zoneinfo import ZoneInfo

        return aware.astimezone(ZoneInfo(tz))
    except Exception:
        return aware


def apply_event_to_doc(doc, event):
    flat = remote_canonical(event)
    doc.topic = flat["topic"] or doc.topic or _("Google Meet")
    doc.start_time = from_zoom_time(flat["start_time"])
    doc.duration = flat["duration"] or doc.duration or 60
    doc.timezone = flat["timezone"] or doc.timezone
    doc.agenda = flat["agenda"]
    for k, v in recurrence_to_fields(event.get("recurrence")).items():
        doc.set(k, v)
    statuses = {(a.get("email") or "").lower(): a for a in (event.get("attendees") or [])}
    existing = {(r.email or "").lower(): r for r in (doc.get("invitees") or [])}
    doc.set("invitees", [])
    for r in flat["invitees"]:
        a = statuses.get(r["email"]) or {}
        doc.append("invitees", {"email": r["email"], "optional": r["optional"],
                                "full_name": a.get("displayName") or (existing.get(r["email"]).full_name
                                                                      if existing.get(r["email"]) else None),
                                "response_status": a.get("responseStatus")})
    doc.zoom_meeting_id = event.get("id")
    doc.join_url = event.get("hangoutLink") or _video_uri(event) or doc.join_url
    doc.meeting_code = (event.get("conferenceData") or {}).get("conferenceId") or doc.meeting_code
    doc.event_type = "Meeting"


def _video_uri(event):
    for ep in (event.get("conferenceData") or {}).get("entryPoints") or []:
        if ep.get("entryPointType") == "video":
            return ep.get("uri")
    return None


def _mark_synced(doc, event):
    doc.base_snapshot = canonical_json(remote_canonical(event))
    doc.sync_status = "Synced"
    doc.sync_error = ""
    doc.pending_action = ""
    doc.last_synced_at = now_datetime()


def _save(doc):
    doc.flags.zoomops_from_sync = True
    doc.flags.ignore_permissions = True
    doc.flags.ignore_mandatory = True
    doc.save()


def _is_meet(event):
    conf = event.get("conferenceData") or {}
    return bool(event.get("hangoutLink")) or ((conf.get("conferenceSolution") or {}).get("key") or {}).get("type") == "hangoutsMeet"


# ---------------------------------------------------------------------------- push (Desk -> Google)
def push_record(doctype, name, action="sync"):
    from zoomops.meetings import create_lock

    lock = get_lock(f"{doctype}:{name}", timeout=180, blocking_timeout=120)
    if not lock.acquire():
        raise ZoomTransientError(f"{doctype} {name} is locked by another sync; will retry")
    creating = None
    try:
        row = frappe.db.get_value(doctype, name, ["zoom_account", "zoom_meeting_id"], as_dict=True)
        if row and not row.zoom_meeting_id and action != "delete":
            creating = create_lock(row.zoom_account)
            if not creating.acquire():
                raise ZoomTransientError(f"{doctype} {name}: account busy importing; will retry")
        _push(doctype, name, action)
        frappe.db.commit()
    finally:
        for held in (creating, lock):
            if held is not None:
                try:
                    held.release()
                except Exception:
                    pass


def _push(doctype, name, action):
    from zoomops.meetings import LOCKED_STATES, create_conflict, three_way_merge

    doc = frappe.get_doc(doctype, name)
    if doc.sync_status in LOCKED_STATES:
        return
    if doc.sync_status == "Conflict" and action != "delete":
        return
    try:
        client = host_client(doc.host, origin="Scheduler")
        params = {"conferenceDataVersion": 1, "sendUpdates": "all"}
        if action == "delete" or doc.pending_action == "Delete":
            if doc.zoom_meeting_id:
                try:
                    client.request("DELETE", f"{CAL}/{doc.zoom_meeting_id}", CALENDAR, params={"sendUpdates": "all"})
                except ZoomAPIError as e:
                    if not e.not_found:
                        raise
            doc.sync_status = "Deleted"
            doc.pending_action = ""
            doc.sync_error = ""
            _save(doc)
            write_audit("Meeting Cancelled in Google", doctype, doc.name, doc.zoom_account, origin="Scheduler")
            return

        local = local_canonical(doc)
        if not doc.zoom_meeting_id:
            body = to_event(local, doc)
            body["conferenceData"] = {"createRequest": {"requestId": f"{doc.name}-{frappe.generate_hash(length=8)}",
                                                        "conferenceSolutionKey": {"type": "hangoutsMeet"}}}
            event = client.request("POST", CAL, CALENDAR, params=params, json_body=body)
            event = _wait_for_conference(client, event)
            apply_event_to_doc(doc, event)
            _mark_synced(doc, event)
            doc.source = doc.source or "Desk"
            _save(doc)
            frappe.db.set_value("Meeting Host", doc.host, "manage_meetings", 1, update_modified=False)
            write_audit("Meeting Created in Google", doctype, doc.name, doc.zoom_account,
                        after=remote_canonical(event), origin="Scheduler")
            return

        remote_event = client.get(f"{CAL}/{doc.zoom_meeting_id}", CALENDAR)
        if remote_event.get("status") == "cancelled":
            mark_deleted_remotely(doc, "Scheduler")
            return
        remote = remote_canonical(remote_event)
        base = json_loads(doc.base_snapshot, {}) or remote
        auto = cint(frappe.db.get_single_value("ZoomOps Settings", "enable_auto_merge") or 1)
        merged, conflicts, push_keys = three_way_merge(base, local, remote, auto_merge=bool(auto))
        if conflicts:
            create_conflict(doc, base, local, remote, conflicts)
            return
        event = remote_event
        if push_keys:
            event = client.request("PATCH", f"{CAL}/{doc.zoom_meeting_id}", CALENDAR, params=params,
                                   json_body=to_event(merged, doc, keys=push_keys))
        apply_event_to_doc(doc, event)
        _mark_synced(doc, event)
        _save(doc)
        if push_keys:
            write_audit("Meeting Updated in Google", doctype, doc.name, doc.zoom_account,
                        before=remote, after=merged, origin="Scheduler")
    except ZoomTransientError as e:
        frappe.db.rollback()
        frappe.db.set_value(doctype, name, {"sync_status": "Pending", "sync_error": str(e)[:500]}, update_modified=False)
    except (ZoomAPIError, ZoomAuthError) as e:
        frappe.db.rollback()
        frappe.db.set_value(doctype, name, {"sync_status": "Failed", "sync_error": str(e)[:500]})
        write_audit("Meeting Sync Failed", doctype, name, doc.zoom_account, after={"error": str(e)}, origin="Scheduler")


def _wait_for_conference(client, event):
    """The Meet link can take a moment after the event is created."""
    for wait in (1, 2, 4):
        status = (((event.get("conferenceData") or {}).get("createRequest") or {}).get("status") or {}).get("statusCode")
        if event.get("hangoutLink") or status not in ("pending", None):
            return event
        time.sleep(wait)
        event = client.get(f"{CAL}/{event['id']}", CALENDAR, params={"conferenceDataVersion": 1})
    return event


def mark_deleted_remotely(doc, origin="Scheduler"):
    if doc.sync_status in ("Deleted", "Deleted Remotely"):
        return
    frappe.db.set_value(doc.doctype, doc.name, {"sync_status": "Deleted Remotely", "zoom_status": ""}, update_modified=False)
    write_audit("Meeting Deleted in Google", doc.doctype, doc.name, doc.zoom_account, origin=origin)


def resolve_conflict(conflict, doc, resolution):
    client = host_client(doc.host, origin="Desk")
    event = client.get(f"{CAL}/{doc.zoom_meeting_id}", CALENDAR)
    if resolution == "Keep Remote":
        apply_event_to_doc(doc, event)
        _mark_synced(doc, event)
        _save(doc)
    elif resolution == "Keep Local":
        doc.base_snapshot = canonical_json(remote_canonical(event))
        doc.sync_status = "Pending"
        doc.sync_error = ""
        _save(doc)
        from zoomops.meetings import enqueue_push

        enqueue_push(doc.name, doctype=doc.doctype)
    else:
        frappe.throw(_("Unknown resolution {0}").format(resolution))


def check_now(doc):
    """Check in Google: refresh the meeting from Calendar, or mark it deleted."""
    if doc.sync_status == "Completed" or doc.source == GOOGLE and doc.meeting_type == "Instant":
        return "exists"  # a past Meet call without a calendar event: nothing to check
    client = host_client(doc.host, origin="Desk")
    try:
        event = client.get(f"{CAL}/{doc.zoom_meeting_id}", CALENDAR)
    except ZoomAPIError as e:
        if e.not_found:
            mark_deleted_remotely(doc, "Desk")
            frappe.db.commit()
            return "deleted"
        raise
    if event.get("status") == "cancelled":
        mark_deleted_remotely(doc, "Desk")
        frappe.db.commit()
        return "deleted"
    if doc.sync_status in ("Pending", "Conflict", "Failed"):
        return "pending"
    upsert_event(doc.zoom_account, doc.host, event, origin="API")
    frappe.db.commit()
    return "exists"


def invitation_text(doc):
    lines = [doc.topic or ""]
    if doc.start_time:
        lines.append(f"{get_datetime(doc.start_time):%A, %d %B %Y · %H:%M} ({doc.timezone or ''}), {cint(doc.duration)} min")
    lines += ["", _("Join with Google Meet: {0}").format(doc.join_url or "")]
    if doc.meeting_code:
        lines.append(_("Meeting code: {0}").format(doc.meeting_code))
    return "\n".join(lines)


# ---------------------------------------------------------------------------- pull (Google -> ZoomOps)
def upsert_event(account, host, event, origin="Scheduler"):
    """Create or update the Online Meeting for one Calendar event the host organises."""
    from zoomops.meetings import create_lock

    event_id = event.get("id")
    name = frappe.db.get_value("Online Meeting", {"zoom_meeting_id": event_id, "zoom_account": account})
    if event.get("status") == "cancelled":
        if name:
            mark_deleted_remotely(frappe.get_doc("Online Meeting", name), origin)
        return name
    if not _is_meet(event) or not (event.get("start") or {}).get("dateTime"):
        return name  # not a Meet meeting, or an all-day event
    if name:
        doc = frappe.get_doc("Online Meeting", name)
        if doc.sync_status in SKIP_STATES:
            return name
        remote = remote_canonical(event)
        if remote == json_loads(doc.base_snapshot, {}):
            frappe.db.set_value("Online Meeting", name, "last_synced_at", now_datetime(), update_modified=False)
            return name
        before = json_loads(doc.base_snapshot, {})
        apply_event_to_doc(doc, event)
        _mark_synced(doc, event)
        _save(doc)
        write_audit("Meeting Updated in Google", "Online Meeting", name, account, before=before, after=remote, origin=origin)
        return name
    lock = create_lock(account)
    if not lock.acquire():
        raise ZoomTransientError(f"Another process is creating meetings in {account}; will retry")
    try:
        frappe.db.commit()  # see meetings.upsert_from_remote: read what other jobs committed
        name = frappe.db.get_value("Online Meeting", {"zoom_meeting_id": event_id, "zoom_account": account})
        if name:
            return name
        doc = frappe.new_doc("Online Meeting")
        doc.zoom_account = account
        doc.host = host
        doc.source = GOOGLE
        apply_event_to_doc(doc, event)
        _mark_synced(doc, event)
        doc.flags.zoomops_from_sync = True
        doc.flags.ignore_permissions = True
        doc.flags.ignore_mandatory = True
        doc.insert()
        write_audit("Meeting Imported from Google", "Online Meeting", doc.name, account,
                    after=remote_canonical(event), origin=origin)
        return doc.name
    finally:
        try:
            lock.release()
        except Exception:
            pass


def managed_hosts(account):
    return frappe.get_all("Meeting Host", filters={"zoom_account": account, "manage_meetings": 1},
                          fields=["name", "email"])


def sync_account(account):
    """Every 15 minutes: hosts, managed hosts' Meet meetings, deletions, runs, attendance, recordings."""
    started = now_datetime()
    problems, counts = [], {"meetings": 0, "runs": 0, "recordings": 0}
    try:
        hosts = sync_hosts(account)
        frappe.db.commit()
    except ZoomError as e:
        _finish(account, started, _("Directory failed: {0}").format(getattr(e, "message", str(e))), error=True)
        return
    for h in managed_hosts(account):
        client = GoogleClient(account, h.email, origin="Scheduler")
        try:
            counts["meetings"] += _sync_host_calendar(account, h, client)
            frappe.db.commit()
        except ZoomError as e:
            frappe.db.rollback()
            problems.append(f"{h.email} calendar: {getattr(e, 'message', str(e))}")
        try:
            runs, recs = pull_conferences(account, h, client, since=add_to_date(now_datetime(), days=-SYNC_PAST_DAYS))
            counts["runs"] += runs
            counts["recordings"] += recs
            frappe.db.commit()
        except ZoomError as e:
            frappe.db.rollback()
            problems.append(f"{h.email} Meet: {getattr(e, 'message', str(e))}")
    summary = _("{0} users, {1} managed; {2} meetings checked, {3} runs, {4} recording files").format(
        len(hosts), len(managed_hosts(account)), counts["meetings"], counts["runs"], counts["recordings"])
    if problems:
        summary += ". " + _("Problems: {0}").format(" | ".join(list(dict.fromkeys(problems))[:3]))
    _finish(account, started, summary, error=bool(problems) and not counts["meetings"])


def _finish(account, started, summary, error=False):
    values = {"last_sync": started, "last_sync_status": summary[:1000]}
    if error:
        values["last_error"] = summary[:1000]
    else:
        values["auth_status"] = "Active"
    frappe.db.set_value("Meeting Account", account, values, update_modified=False)
    frappe.db.commit()


def _sync_host_calendar(account, host, client):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    params = {"timeMin": (now - timedelta(days=SYNC_PAST_DAYS)).isoformat(),
              "timeMax": (now + timedelta(days=SYNC_FUTURE_DAYS)).isoformat(),
              "singleEvents": "false", "showDeleted": "true", "maxResults": 250, "conferenceDataVersion": 1}
    seen, count = set(), 0
    for event in client.paginate(CAL, CALENDAR, "items", params=params):
        organizer = (event.get("organizer") or {}).get("email", "").lower()
        if organizer and organizer != (host.email or "").lower():
            continue  # invited to someone else's meeting: that organiser's record covers it
        seen.add(event.get("id"))
        upsert_event(account, host.name, event)
        count += 1
    # synced meetings in the window that Calendar did not return: deleted outright?
    window = frappe.get_all("Online Meeting", filters={
        "zoom_account": account, "host": host.name, "sync_status": "Synced",
        "start_time": ["between", [add_to_date(now_datetime(), days=-SYNC_PAST_DAYS), add_to_date(now_datetime(), days=SYNC_FUTURE_DAYS)]]},
        fields=["name", "zoom_meeting_id", "meeting_type"])
    for m in window:
        if m.zoom_meeting_id in seen or m.meeting_type == "Recurring (Fixed Time)":
            continue
        try:
            event = client.get(f"{CAL}/{m.zoom_meeting_id}", CALENDAR)
            if event.get("status") == "cancelled":
                mark_deleted_remotely(frappe.get_doc("Online Meeting", m.name))
        except ZoomAPIError as e:
            if e.not_found:
                mark_deleted_remotely(frappe.get_doc("Online Meeting", m.name))
    return count


# ---------------------------------------------------------------------------- runs, attendance, recordings
def pull_conferences(account, host, client, since):
    """Conference records the host organised since `since` -> runs; finished runs -> recordings."""
    from zoomops.sync import insert_instance

    flt = f'start_time>="{to_zoom_time(since)}"'
    runs = recs = 0
    live_codes, seen_codes = set(), set()
    for rec in client.paginate(f"{MEET_API}/conferenceRecords", MEET, "conferenceRecords",
                               params={"filter": flt, "pageSize": 100}):
        rec_name = rec.get("name")
        existing = frappe.db.get_value("Meeting Instance", {"zoom_uuid": rec_name},
                                       ["name", "status", "zoom_meeting_id", "zoom_meeting"], as_dict=True)
        if existing:
            code, meeting = existing.zoom_meeting_id, existing.zoom_meeting
        else:
            try:
                code = (client.get(f"{MEET_API}/{rec.get('space')}", MEET) or {}).get("meetingCode")
            except ZoomAPIError:
                code = None
            meeting = _meeting_for_code(account, host, code, rec)
        start, end = from_zoom_time(rec.get("startTime")), from_zoom_time(rec.get("endTime"))
        if code:
            seen_codes.add(code)
            if not end:
                live_codes.add(code)
        if existing:
            if existing.status != "Finalized" and end:
                frappe.db.set_value("Meeting Instance", existing.name, {
                    "actual_end": end, "status": "Ended",
                    "duration_min": round((end - start).total_seconds() / 60, 1) if start else None})
            inst = existing.name
        else:
            inst = insert_instance({
                "event_type": "Meeting",
                "zoom_uuid": rec_name,
                "zoom_meeting_id": code,
                "zoom_meeting": meeting,
                "zoom_account": account,
                "host": host.name,
                "topic": frappe.db.get_value("Online Meeting", meeting, "topic") if meeting else _("Google Meet {0}").format(code or ""),
                "actual_start": start,
                "actual_end": end,
                "duration_min": round((end - start).total_seconds() / 60, 1) if (start and end) else None,
                "status": "Ended" if end else "Live",
            })
            runs += 1
        if end and inst:
            recs += pull_artifacts(account, host, client, rec_name, inst, meeting)
    # running status on the meetings (Control Room "running now")
    for m in frappe.get_all("Online Meeting", filters={"zoom_account": account, "host": host.name,
                                                       "meeting_code": ["in", list(seen_codes) or ["-"]]},
                            fields=["name", "meeting_code", "zoom_status"]):
        status = "started" if m.meeting_code in live_codes else "finished"
        if m.zoom_status != status:
            frappe.db.set_value("Online Meeting", m.name, "zoom_status", status, update_modified=False)
    return runs, recs


def _meeting_for_code(account, host, code, rec):
    if code:
        name = frappe.db.get_value("Online Meeting", {"meeting_code": code, "zoom_account": account})
        if name:
            return name
    # a Meet call started without a ZoomOps/Calendar meeting (e.g. meet.new): keep it as a past record
    start = from_zoom_time(rec.get("startTime"))
    end = from_zoom_time(rec.get("endTime"))
    doc = frappe.new_doc("Online Meeting")
    doc.update({"zoom_account": account, "host": host.name, "event_type": "Meeting", "meeting_type": "Instant",
                "topic": _("Google Meet {0}").format(code or ""), "start_time": start,
                "duration": max(int((end - start).total_seconds() // 60), 1) if (start and end) else 1,
                "meeting_code": code, "zoom_meeting_id": code, "source": GOOGLE,
                "sync_status": "Completed", "last_synced_at": now_datetime()})
    doc.flags.zoomops_from_sync = True
    doc.flags.ignore_permissions = True
    doc.flags.ignore_mandatory = True
    doc.insert()
    return doc.name


def pull_artifacts(account, host, client, rec_name, instance, meeting):
    """Recordings (Drive files) and transcripts (Google Docs) of one finished conference."""
    from zoomops.archive import initial_status

    added = 0
    topic = frappe.db.get_value("Meeting Instance", instance, "topic")
    items = []
    for r in client.paginate(f"{MEET_API}/{rec_name}/recordings", MEET, "recordings", params={"pageSize": 100}):
        dest = r.get("driveDestination") or {}
        if dest.get("file"):
            items.append((r, "MP4", "mp4", "Meet recording", dest["file"],
                          f"{DRIVE_API}/{dest['file']}?alt=media&supportsAllDrives=true", dest.get("exportUri")))
    for t in client.paginate(f"{MEET_API}/{rec_name}/transcripts", MEET, "transcripts", params={"pageSize": 100}):
        dest = t.get("docsDestination") or {}
        if dest.get("document"):
            items.append((t, "TRANSCRIPT", "txt", "Meet transcript", dest["document"],
                          f"{DRIVE_API}/{dest['document']}/export?mimeType=text/plain", dest.get("exportUri")))
    for item, ftype, ext, rtype, file_id, download, view in items:
        state = item.get("state")
        values = {
            "meeting_instance": instance, "zoom_meeting": meeting, "zoom_account": account, "host": host.name,
            "event_type": "Meeting", "topic": topic, "recording_type": rtype, "file_type": ftype,
            "file_extension": ext, "recording_start": from_zoom_time(item.get("startTime")),
            "recording_end": from_zoom_time(item.get("endTime")),
            "status": "completed" if state == "FILE_GENERATED" else "processing",
            "play_url": view, "download_url": download,
        }
        if ftype == "MP4" and state == "FILE_GENERATED":
            try:
                size = cint((client.get(f"{DRIVE_API}/{file_id}", DRIVE,
                                        params={"fields": "size", "supportsAllDrives": "true"}) or {}).get("size"))
                if size:
                    values["file_size_bytes"] = size
                    values["file_size_mb"] = round(size / 1048576, 1)
            except ZoomError:
                pass
        name = frappe.db.get_value("Meeting Recording", {"recording_file_id": item.get("name")})
        if name:
            current = frappe.db.get_value("Meeting Recording", name, ["status", "archive_status"], as_dict=True)
            changes = {k: v for k, v in values.items() if v not in (None, "")}
            if not current.archive_status and changes.get("status") == "completed":
                changes["archive_status"] = initial_status(ftype, download)
            frappe.db.set_value("Meeting Recording", name, changes, update_modified=current.status != values["status"])
        else:
            frappe.get_doc({"doctype": "Meeting Recording", "recording_file_id": item.get("name"),
                            "archive_status": initial_status(ftype, download) if state == "FILE_GENERATED" else None,
                            **values}).insert(ignore_permissions=True)
            added += 1
    return added


def finalize_instance(instance_name):
    """Attendance for one finished Google Meet run: participants and their join/leave sessions."""
    from zoomops.analytics import compute_instance_metrics

    inst = frappe.get_doc("Meeting Instance", instance_name)
    if inst.status == "Finalized":
        return
    attempts = cint(inst.finalize_attempts) + 1
    try:
        client = host_client(inst.host, origin="Scheduler")
        rows = []
        for p in client.paginate(f"{MEET_API}/{inst.zoom_uuid}/participants", MEET, "participants", params={"pageSize": 250}):
            who = p.get("signedinUser") or p.get("anonymousUser") or p.get("phoneUser") or {}
            user_id = (p.get("signedinUser") or {}).get("user", "").replace("users/", "") or None
            email = frappe.db.get_value("Meeting Host", user_id, "email") if user_id else None
            for s in client.paginate(f"{MEET_API}/{p['name']}/participantSessions", MEET, "participantSessions",
                                     params={"pageSize": 250}):
                rows.append((p, who, user_id, email, s))
    except ZoomError as e:
        frappe.db.set_value("Meeting Instance", instance_name, "finalize_attempts", attempts)
        if attempts >= 3:
            frappe.db.set_value("Meeting Instance", instance_name, "status", "Finalized")
        frappe.log_error(title=f"ZoomOps: Google attendance for {instance_name}", message=str(e))
        return
    domains = internal_domains()
    frappe.db.delete("Meeting Participant Session", {"meeting_instance": instance_name})
    for p, who, user_id, email, s in rows:
        join, leave = from_zoom_time(s.get("startTime")), from_zoom_time(s.get("endTime"))
        frappe.get_doc({
            "doctype": "Meeting Participant Session",
            "meeting_instance": instance_name,
            "zoom_meeting": inst.zoom_meeting,
            "zoom_account": inst.zoom_account,
            "display_name": who.get("displayName"),
            "user_email": email,
            "join_time": join,
            "leave_time": leave,
            "duration_sec": int((leave - join).total_seconds()) if (join and leave) else 0,
            "participant_user_id": user_id,
            "participant_uuid": p.get("name"),
            "internal_user": 1 if (email or (user_id and frappe.db.exists("Meeting Host", user_id))
                                   or is_internal_email(email, domains)) else 0,
            "frappe_user": user_for_email(email),
            "source": "Report",
            "session_key": sha256(f"{instance_name}|google|{s.get('name')}")[:40],
        }).insert(ignore_permissions=True)
    frappe.db.set_value("Meeting Instance", instance_name, {"finalize_attempts": attempts, "status": "Finalized"})
    compute_instance_metrics(instance_name)
    frappe.db.commit()


def import_history(account, days=90):
    """Import Past Meetings for Google: every conference the managed hosts organised in `days` days."""
    days = min(max(cint(days) or 90, 1), 180)
    since = add_to_date(now_datetime(), days=-days)
    runs = recs = 0
    problems = []
    for h in managed_hosts(account):
        try:
            r, c = pull_conferences(account, h, GoogleClient(account, h.email, origin="Scheduler"), since)
            runs += r
            recs += c
            frappe.db.commit()
        except ZoomError as e:
            frappe.db.rollback()
            problems.append(f"{h.email}: {getattr(e, 'message', str(e))}")
    summary = _("History ({0} days): {1} past runs, {2} recording files").format(days, runs, recs)
    if not managed_hosts(account):
        summary += ". " + _("No users have 'Manage This User's Meetings' ticked on their Meeting Host.")
    if problems:
        summary += ". " + _("Problems: {0}").format(" | ".join(problems[:3]))
    _finish(account, now_datetime(), summary)


def download_headers(recording):
    """Authorization for the archive job: the Drive file belongs to the meeting's host."""
    email = frappe.db.get_value("Meeting Host", recording.host, "email") if recording.host else None
    if not email:
        raise ZoomAPIError(_("The recording has no host, so its Google Drive file cannot be read."))
    return GoogleClient(recording.zoom_account, email, origin="Scheduler").auth_header(DRIVE)
