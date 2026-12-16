"""Copy Zoom cloud recordings to a storage folder (a Synology NAS share mounted on this server).

Layout inside the folder:
    <Account>/<YYYY>/<MM>/<YYYY-MM-DD HHMM> <Topic>/<recording type>.<ext>

Safety:
- The folder must contain the marker file written by "Check Storage Folder". If the NAS
  share is not mounted, the marker is missing and nothing is written, so recordings never
  fill the server's own disk.
- Files are written under a temporary name and renamed when complete, after the size has
  been checked against Zoom's. Two servers sharing one folder do not corrupt each other:
  a file that already exists with the right size is simply recorded as saved.
"""
import os
import re
import shutil
import socket
import time
import uuid

import requests

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, flt, get_datetime, now_datetime

from zoomops.audit import write_audit
from zoomops.auth import get_access_token, invalidate_token
from zoomops.utils import get_cache

MARKER = ".zoomops-storage"
MAX_ATTEMPTS = 5
BUDGET_SECONDS = 180
CHUNK = 8 * 1024 * 1024

TYPE_GROUPS = {
    "archive_video": {"MP4"},
    "archive_audio": {"M4A"},
    "archive_transcript": {"TRANSCRIPT", "CC", "VTT"},
    "archive_chat": {"CHAT", "CHAT_MESSAGE"},
}
EXTENSIONS = {"MP4": "mp4", "M4A": "m4a", "TRANSCRIPT": "vtt", "CC": "vtt", "VTT": "vtt", "CHAT": "txt",
              "CHAT_MESSAGE": "txt", "TIMELINE": "json", "CSV": "csv", "SUMMARY": "json"}
MIME = {"mp4": "video/mp4", "m4a": "audio/mp4", "vtt": "text/vtt", "txt": "text/plain", "json": "application/json",
        "csv": "text/csv"}


class StorageUnavailable(Exception):
    pass


def settings():
    return frappe.get_cached_doc("ZoomOps Settings")


def wanted(file_type, s=None):
    s = s or settings()
    ft = (file_type or "").upper()
    for field, types in TYPE_GROUPS.items():
        if ft in types:
            return bool(cint(s.get(field)))
    return bool(cint(s.get("archive_other")))


def initial_status(file_type, download_url=None):
    """archive_status for a newly seen or updated recording file."""
    s = settings()
    if not cint(s.archive_recordings):
        return None
    if not download_url or not wanted(file_type, s):
        return "Not Selected"  # Zoom offers no download for some files (e.g. AI summaries)
    return "Pending"


def root():
    path = (settings().archive_root or "").strip()
    if not path or not os.path.isabs(path):
        raise StorageUnavailable(_("Set an absolute Storage Folder in ZoomOps Settings."))
    if not os.path.isdir(path):
        raise StorageUnavailable(_("Storage folder {0} does not exist. Is the NAS share mounted?").format(path))
    if not os.path.exists(os.path.join(path, MARKER)):
        raise StorageUnavailable(_("Storage folder {0} is not prepared or the NAS share is not mounted "
                                   "(marker file missing). Run Check Storage Folder in ZoomOps Settings.").format(path))
    return os.path.realpath(path)


def _clean(text, limit=80):
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", str(text or "")).strip(" .")
    return re.sub(r"\s+", " ", text)[:limit].strip(" .") or "Untitled"


def relative_path(rec):
    start = get_datetime(rec.recording_start or rec.creation)
    folder = f"{start:%Y-%m-%d %H%M} {_clean(rec.topic)}"  # Zoom data only, so every server picks the same path
    ft = (rec.file_type or "FILE").upper()
    ext = (rec.file_extension or EXTENSIONS.get(ft) or "bin").lower()
    kind = _clean(rec.recording_type or ft, 60).replace(" ", "_").lower()
    name = f"{kind}_{rec.recording_file_id[-8:]}.{ext}" if rec.recording_file_id else f"{kind}.{ext}"
    return os.path.join(_clean(rec.zoom_account, 60), f"{start:%Y}", f"{start:%m}", folder, name)


def _safe_join(base, rel):
    full = os.path.realpath(os.path.join(base, rel))
    if not full.startswith(base + os.sep):
        raise StorageUnavailable(_("Invalid storage path."))
    return full


# ---------------------------------------------------------------- scheduler
def queue_pending():
    """Every 5 minutes: hand pending recordings to background downloads."""
    s = settings()
    if not cint(s.archive_recordings):
        return
    try:
        root()
    except StorageUnavailable as e:
        frappe.db.set_single_value("ZoomOps Settings", "archive_status", f"{now_datetime():%Y-%m-%d %H:%M} Not writing: {e}")
        return
    # downloads that were cut off (worker restarted) go back to Pending after 3 hours
    for name in frappe.get_all("Meeting Recording", filters={"archive_status": "Downloading",
                               "modified": ["<", add_to_date(now_datetime(), hours=-3)]}, pluck="name"):
        frappe.db.set_value("Meeting Recording", name, "archive_status", "Pending")
    if frappe.db.exists("Meeting Recording", {"archive_status": "Pending", "status": ["!=", "processing"],
                                           "archive_attempts": ["<", MAX_ATTEMPTS]}):
        # One batch job at a time, so downloads never crowd out the 15-minute syncs on the long queue
        frappe.enqueue("zoomops.archive.archive_batch", queue="long", timeout=4 * 3600,
                       job_id="zoomops-archive-batch", deduplicate=True)


def archive_batch(budget_seconds=BUDGET_SECONDS):
    """Download pending files one after another for about `budget_seconds`, then stop.

    Whatever is left waits for the next 5-minute run; jobs queued meanwhile (syncs,
    attendance) run in between. A single large file may run past the budget.
    """
    started = time.monotonic()
    tried = []
    while time.monotonic() - started < budget_seconds:
        try:
            root()
        except StorageUnavailable:
            return  # NAS gone: stop; queue_pending reports it
        filters = {"archive_status": "Pending", "status": ["!=", "processing"], "archive_attempts": ["<", MAX_ATTEMPTS]}
        if tried:
            filters["name"] = ["not in", tried]  # each file at most once per batch; failures wait for the next run
        rows = frappe.get_all("Meeting Recording", filters=filters, pluck="name", order_by="recording_start desc", limit=1)
        if not rows:
            return
        tried.append(rows[0])
        archive_recording(rows[0])


def archive_recording(name):
    rec = frappe.get_doc("Meeting Recording", name)
    if rec.archive_status not in ("Pending", "Failed") or (rec.status or "").lower() == "processing":
        return
    try:
        base = root()
    except StorageUnavailable as e:
        _fail(rec, str(e), count=False)
        return
    rel = relative_path(rec)
    full = _safe_join(base, rel)
    expected = int(flt(rec.file_size_bytes))
    if os.path.exists(full) and (not expected or os.path.getsize(full) == expected):
        _saved(rec, rel, full)  # already there (e.g. saved by the other server)
        return
    if not rec.download_url:
        frappe.db.set_value("Meeting Recording", name, {
            "archive_status": "Not Selected",
            "archive_error": _("Zoom offers no download for this file (type {0}).").format(rec.file_type or "?")})
        frappe.db.commit()
        return
    frappe.db.set_value("Meeting Recording", name, {"archive_status": "Downloading", "archive_error": ""})
    frappe.db.commit()
    os.makedirs(os.path.dirname(full), exist_ok=True)
    tmp = f"{full}.part-{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
    try:
        _download(rec, tmp)
        got = os.path.getsize(tmp)
        if expected and got != expected:
            raise IOError(_("Size mismatch: Zoom says {0} bytes, received {1}").format(expected, got))
        if got == 0:
            raise IOError(_("Zoom returned an empty file"))
        os.replace(tmp, full)
        _saved(rec, rel, full)
    except Exception as e:  # network, Zoom or disk problem: retried later
        if os.path.exists(tmp):
            os.remove(tmp)
        _fail(rec, str(e)[:900])


def _download(rec, tmp):
    from zoomops.google_meet import download_headers, invalidate, is_google

    google = is_google(rec.zoom_account)
    for attempt in range(2):
        if google:
            if attempt:
                invalidate(rec.zoom_account)
            headers = download_headers(rec)
        else:
            headers = {"Authorization": f"Bearer {get_access_token(rec.zoom_account, force=attempt > 0)}"}
        with requests.get(rec.download_url, headers=headers, stream=True,
                          allow_redirects=True, timeout=(15, 300)) as resp:
            if resp.status_code == 401 and attempt == 0:
                invalidate_token(rec.zoom_account)
                continue
            ctype = resp.headers.get("Content-Type", "")
            if resp.status_code >= 400 or ("json" in ctype and (rec.file_type or "").upper() not in ("TIMELINE", "SUMMARY")):
                raise IOError(_("Zoom refused the download ({0}): {1}").format(resp.status_code, resp.text[:300]))
            with open(tmp, "wb") as out:
                for chunk in resp.iter_content(CHUNK):
                    if chunk:
                        out.write(chunk)
            return
    raise IOError(_("Zoom rejected the access token for downloads"))


def _saved(rec, rel, full):
    frappe.db.set_value("Meeting Recording", rec.name, {
        "archive_status": "Saved", "archive_path": rel, "archived_at": now_datetime(), "archive_error": "",
        "archive_size_mb": round(os.path.getsize(full) / 1048576, 1),
    })
    frappe.db.commit()


def _fail(rec, message, count=True):
    attempts = cint(rec.archive_attempts) + (1 if count else 0)
    frappe.db.set_value("Meeting Recording", rec.name, {
        "archive_status": "Failed" if attempts >= MAX_ATTEMPTS else "Pending",
        "archive_attempts": attempts, "archive_error": message,
    })
    frappe.db.commit()


# ---------------------------------------------------------------- Desk actions
@frappe.whitelist()
def check_storage(create_marker=1):
    """ZoomOps Settings → Check Storage Folder: verify the folder is writable and prepare it."""
    frappe.only_for(("System Manager", "ZoomOps Admin"))
    path = (settings().archive_root or "").strip()
    if not path or not os.path.isabs(path):
        frappe.throw(_("Set an absolute Storage Folder first, e.g. /mnt/zoom-recordings"))
    if not os.path.isdir(path):
        frappe.throw(_("Folder {0} does not exist on this server. Mount the NAS share there first.").format(path))
    probe = os.path.join(path, f".write-test-{uuid.uuid4().hex[:8]}")
    try:
        with open(probe, "w") as fh:
            fh.write("ok")
        os.remove(probe)
    except OSError as e:
        frappe.throw(_("This server cannot write to {0}: {1}").format(path, e))
    if cint(create_marker):
        with open(os.path.join(path, MARKER), "w") as fh:
            fh.write("ZoomOps stores Zoom recordings in this folder. Do not delete this file.\n")
    usage = shutil.disk_usage(path)
    status = _("{0}: OK, writable. Free {1} of {2}.").format(
        f"{now_datetime():%Y-%m-%d %H:%M}", _human(usage.free), _human(usage.total))
    if usage.total < 50 * 1024 ** 3:
        status += " " + _("Warning: under 50 GB in total; is this the server's own disk rather than the NAS?")
    frappe.db.set_single_value("ZoomOps Settings", "archive_status", status)
    return status


@frappe.whitelist()
def queue_existing():
    """Mark every recording not yet stored as Pending (after turning storage on)."""
    frappe.only_for(("System Manager", "ZoomOps Admin"))
    s = settings()
    if not cint(s.archive_recordings):
        frappe.throw(_("Turn on Copy Recordings to Storage Folder first."))
    count = 0
    for r in frappe.get_all("Meeting Recording", filters={"archive_status": ["in", ["", None, "Not Selected", "Failed", "Pending"]]},
                            fields=["name", "file_type", "archive_status", "download_url"]):
        new = "Pending" if (r.download_url and wanted(r.file_type, s)) else "Not Selected"
        if new != (r.archive_status or "") or r.archive_status == "Failed":
            frappe.db.set_value("Meeting Recording", r.name, {"archive_status": new, "archive_attempts": 0}, update_modified=False)
            count += new == "Pending"
    return count


@frappe.whitelist()
def retry(name):
    doc = frappe.get_doc("Meeting Recording", name)
    doc.check_permission("write")
    frappe.db.set_value("Meeting Recording", name, {"archive_status": "Pending", "archive_attempts": 0, "archive_error": ""})
    frappe.enqueue("zoomops.archive.archive_batch", queue="long", timeout=4 * 3600,
                   job_id="zoomops-archive-batch", deduplicate=True, enqueue_after_commit=True)


@frappe.whitelist(methods=["GET"])
def stream(name, download=0):
    """Play or download the stored copy, with the same permissions as the Meeting Recording record."""
    from werkzeug.utils import send_file

    doc = frappe.get_doc("Meeting Recording", name)
    doc.check_permission("read")
    if doc.archive_status != "Saved" or not doc.archive_path:
        frappe.throw(_("This recording is not on the storage folder yet."))
    try:
        full = _safe_join(root(), doc.archive_path)
    except StorageUnavailable as e:
        frappe.throw(str(e))
    if not os.path.exists(full):
        frappe.throw(_("The stored file is missing: {0}").format(doc.archive_path))
    _log_access(doc, bool(cint(download)))
    ext = full.rsplit(".", 1)[-1].lower()
    return send_file(full, environ=frappe.local.request.environ, mimetype=MIME.get(ext, "application/octet-stream"),
                     as_attachment=bool(cint(download)), download_name=os.path.basename(full), conditional=True,
                     max_age=0)


LOCATION_ROLES = ("System Manager", "ZoomOps Admin", "ZoomOps Manager")


@frappe.whitelist()
def locations(name):
    """Where a stored recording is: Frappe play/download links for everyone who can read the record;
    the NAS paths and File Station link only for ZoomOps Admins and Managers."""
    from urllib.parse import quote

    from frappe.utils import get_url

    doc = frappe.get_doc("Meeting Recording", name)
    doc.check_permission("read")
    if doc.archive_status != "Saved" or not doc.archive_path:
        return {"saved": False}
    base = get_url(f"/api/method/zoomops.archive.stream?name={quote(doc.name)}")
    out = {"saved": True, "play": base, "download": base + "&download=1"}
    if not set(LOCATION_ROLES) & set(frappe.get_roles()):
        return out
    s = settings()
    rel = doc.archive_path.replace("\\", "/").strip("/")
    folder_rel = os.path.dirname(rel)
    out["stored_as"] = rel
    if s.nas_windows_share:
        share = s.nas_windows_share.strip().rstrip("\\/")
        out["windows"] = share + "\\" + rel.replace("/", "\\")
        out["windows_folder"] = share + "\\" + folder_rel.replace("/", "\\")
    if s.nas_folder_path:
        out["nas"] = s.nas_folder_path.strip().rstrip("/") + "/" + rel
    template = (s.nas_file_station_url or "").strip()
    if template:
        share_name = os.path.basename((s.nas_folder_path or "").strip().rstrip("/")) or \
            re.split(r"[\\/]", (s.nas_windows_share or "").strip().rstrip("\\/"))[-1]
        fs_path = f"/{share_name}/{folder_rel}" if share_name else f"/{folder_rel}"
        out["file_station"] = template.replace("{folder}", quote(quote(fs_path, safe=""), safe="")) \
            if "{folder}" in template else template
    return out


def _log_access(doc, download):
    """One audit entry per person, recording and action within 30 minutes.

    A browser player fetches a file in many pieces (and again on every seek), so only the
    first request of a viewing is recorded, not each piece.
    """
    action = "Recording Downloaded" if download else "Recording Played"
    user = frappe.session.user
    key = f"zoomops:rec-access:{user}:{doc.name}:{int(download)}"
    cache = get_cache()
    if cache.get_value(key):
        return
    cache.set_value(key, 1, expires_in_sec=1800)
    request = getattr(frappe.local, "request", None)
    write_audit(action, "Meeting Recording", doc.name, doc.zoom_account, after={
        "topic": doc.topic, "file": doc.archive_path, "file_type": doc.file_type,
        "zoom_meeting": doc.zoom_meeting,
        "user_agent": (request.headers.get("User-Agent") or "")[:200] if request else None,
    }, origin="Desk")
    frappe.db.commit()  # GET requests are not committed automatically


def apply_retention():
    """Nightly: delete storage copies older than the retention period (records and Zoom's copy stay)."""
    s = settings()
    months = cint(s.archive_retention_months)
    if not cint(s.archive_recordings) or months < 1:
        return
    try:
        base = root()
    except StorageUnavailable:
        return  # NAS not mounted: try again tomorrow, never guess
    cutoff = add_to_date(now_datetime(), months=-months)
    rows = frappe.get_all("Meeting Recording", filters={"archive_status": "Saved", "recording_start": ["<", cutoff]},
                          fields=["name", "archive_path", "zoom_account", "topic", "recording_start", "archive_size_mb"],
                          limit=2000)
    removed = 0
    for r in rows:
        try:
            full = _safe_join(base, r.archive_path or "")
            if os.path.isfile(full):
                os.remove(full)
            _prune_empty_dirs(os.path.dirname(full), base)
        except (OSError, StorageUnavailable) as e:
            frappe.db.set_value("Meeting Recording", r.name, "archive_error", f"Retention delete failed: {e}"[:900])
            continue
        frappe.db.set_value("Meeting Recording", r.name, {"archive_status": "Removed", "archive_error": ""})
        write_audit("Recording Copy Removed (Retention)", "Meeting Recording", r.name, r.zoom_account,
                    before={"file": r.archive_path, "size_mb": r.archive_size_mb, "recorded": str(r.recording_start)},
                    after={"retention_months": months}, origin="Scheduler")
        removed += 1
        if removed % 100 == 0:
            frappe.db.commit()
    frappe.db.commit()
    if removed:
        frappe.db.set_single_value("ZoomOps Settings", "archive_status",
                                   f"{now_datetime():%Y-%m-%d %H:%M}: retention removed {removed} files older than {months} months")


def _prune_empty_dirs(path, base):
    while path.startswith(base + os.sep) and path != base:
        try:
            os.rmdir(path)  # only succeeds when empty
        except OSError:
            return
        path = os.path.dirname(path)


def _human(n):
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if n < 1024 or unit == "PB":
            return f"{n:.1f} {unit}"
        n /= 1024
