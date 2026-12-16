"""Document logic for Online Meeting (meetings and webinars)."""
import frappe
from frappe import _
from frappe.utils import add_to_date, cint, get_datetime, get_system_timezone, now_datetime

from zoomops.audit import write_audit
from zoomops.meetings import DELETED_STATES, LOCKED_STATES, RECURRING_FIXED, enqueue_push, kind_of, local_canonical
from zoomops.utils import json_loads

EVENT_TABLES = ("Online Meeting",)


def _origin():
    request = getattr(frappe, "request", None)
    path = getattr(request, "path", "") or ""
    return "API" if "/api/resource" in path else "Desk"


def find_host_clash(host, start, end, exclude_doctype=None, exclude_name=None):
    """First meeting or webinar of this host overlapping [start, end)."""
    for doctype in EVENT_TABLES:
        rows = frappe.db.sql(
            f"""select name, topic, start_time from `tab{doctype}`
                where host = %s and name != %s
                  and sync_status not in ('Deleted', 'Deleted Remotely')
                  and start_time < %s and end_time > %s
                limit 1""",
            (host, exclude_name if exclude_doctype == doctype else "", end, start),
            as_dict=True,
        )
        if rows:
            rows[0]["doctype"] = doctype
            rows[0]["kind"] = frappe.db.get_value(doctype, rows[0].name, "event_type") or "Meeting"
            return rows[0]
    return None


class ZoomEventController:
    """Mixin used by the ZoomMeeting Document class."""

    def validate(self):
        self.set_end_time()
        if self.flags.zoomops_from_sync:
            return
        self.validate_host()
        self.validate_platform()
        self.validate_schedule()
        self.validate_overlap()
        self.validate_kind()
        if not self.timezone:
            self.timezone = frappe.db.get_single_value("ZoomOps Settings", "default_timezone") or get_system_timezone()
        self.mark_pending_if_changed()

    # hooks for subclasses
    def validate_kind(self):
        pass

    def extra_changed(self):
        return False

    # ------------------------------------------------------------------
    @property
    def _kind(self):
        return kind_of(self)

    def _scheduled(self):
        k = self._kind
        return k.type_map.get(self.get(k.type_field), k.default_type) in k.scheduled_types

    def set_end_time(self):
        if self.start_time and cint(self.duration):
            self.end_time = add_to_date(get_datetime(self.start_time), minutes=cint(self.duration))
        else:
            self.end_time = None

    def validate_host(self):
        host_account = frappe.db.get_value("Meeting Host", self.host, "zoom_account")
        if host_account != self.zoom_account:
            frappe.throw(_("Host {0} belongs to account {1}, not {2}.").format(self.host, host_account, self.zoom_account))
        if not frappe.db.get_value("Meeting Account", self.zoom_account, "enabled"):
            frappe.throw(_("Account {0} is disabled.").format(self.zoom_account))

    def _google(self):
        return frappe.db.get_value("Meeting Account", self.zoom_account, "platform", cache=True) == "Google Meet"

    def _canonical(self):
        if self._google():
            from zoomops.google_meet import local_canonical as google_canonical

            return google_canonical(self)
        return local_canonical(self)

    def validate_platform(self):
        if not self._google():
            if self.get("invitees"):
                frappe.throw(_("Invitees are for Google Meet meetings. For Zoom, share the invitation or use webinar registration."))
            return
        if self.event_type == "Webinar":
            frappe.throw(_("Google Meet has no webinars. Choose a Zoom account for a webinar."))
        if self.meeting_type in ("Instant", "Recurring (No Fixed Time)"):
            frappe.throw(_("Google Meet meetings need a start time: choose Scheduled or Recurring (Fixed Time)."))
        seen = set()
        for row in self.get("invitees") or []:
            row.email = (row.email or "").strip().lower()
            if row.email in seen:
                frappe.throw(_("{0} is listed twice in Invitees.").format(row.email))
            seen.add(row.email)

    def validate_schedule(self):
        if cint(self.duration) <= 0:
            frappe.throw(_("Duration must be greater than zero."))
        if self._scheduled() and not self.start_time:
            frappe.throw(_("Start Time is required."))
        if self.get(self._kind.type_field) == RECURRING_FIXED:
            if not self.recurrence_type:
                frappe.throw(_("Choose how it repeats."))
            if self.recurrence_type == "Weekly" and not self.weekly_days:
                frappe.throw(_("Enter the weekdays, e.g. 2,4 for Monday and Wednesday."))
            if not self.end_times and not self.end_date_time:
                frappe.throw(_("Set End After (occurrences) or an end date for the recurrence."))
        if self.is_new() and self._scheduled() and self.start_time \
                and get_datetime(self.start_time) < add_to_date(now_datetime(), minutes=-5):
            frappe.throw(_("Start Time is in the past."))

    def validate_overlap(self):
        if not self._scheduled() or not self.start_time or cint(self.allow_overlap):
            return
        if cint(frappe.db.get_single_value("ZoomOps Settings", "allow_host_overlap")):
            return
        clash = find_host_clash(self.host, self.start_time, self.end_time, self.doctype, self.name or "")
        if clash:
            frappe.throw(
                _("Host is already booked: {0} {1} ({2}) overlaps this time. Pick another account with "
                  "<b>Find Free Account</b>, change the time, or tick <b>Allow Overlap</b>.").format(
                    _(clash.kind), frappe.bold(clash.topic), clash.start_time
                ),
                title=_("Double booking"),
            )

    def mark_pending_if_changed(self):
        if self.sync_status in DELETED_STATES:
            frappe.throw(_("This was cancelled and can no longer be edited."))
        if self.sync_status == "Completed":
            frappe.throw(_("This is a past session imported from the meeting platform's history and can no longer be edited."))
        changed = self.is_new() or self._canonical() != json_loads(self.base_snapshot, {})
        passcode_changed = not self.is_new() and self.has_value_changed("passcode")
        if not (changed or passcode_changed or self.extra_changed()):
            return
        if self.sync_status == "Conflict":
            frappe.msgprint(_("There is an open sync conflict. Your change is saved and will be considered when the conflict is resolved."),
                            indicator="orange")
            return
        self.sync_status = "Pending"
        self.sync_error = ""
        self.flags.zoomops_needs_push = True

    def on_update(self):
        if self.flags.zoomops_from_sync or not self.flags.zoomops_needs_push:
            return
        k = self._kind
        write_audit(
            f"{k.label} Created in Desk" if not self.get(k.id_field) else f"{k.label} Edited in Desk",
            self.doctype,
            self.name,
            self.zoom_account,
            before=json_loads(self.base_snapshot, None),
            after=self._canonical(),
            origin=_origin(),
        )
        enqueue_push(self.name, doctype=self.doctype)

    def on_trash(self):
        k = self._kind
        if self.get(k.id_field) and self.sync_status not in LOCKED_STATES:
            frappe.throw(_("Cancel it on the meeting platform first (Actions → Cancel), then delete this record."))
        write_audit(f"{k.label} Record Deleted", self.doctype, self.name, self.zoom_account,
                    before=local_canonical(self), origin="Desk")
