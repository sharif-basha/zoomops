from datetime import datetime, time

import frappe
from frappe import _
from frappe.utils import flt, getdate


def execute(filters=None):
    filters = frappe._dict(filters or {})
    columns = [
        {"label": _("Meeting"), "fieldname": "meeting_instance", "fieldtype": "Link", "options": "Zoom Meeting Instance", "width": 120},
        {"label": _("Topic"), "fieldname": "topic", "fieldtype": "Data", "width": 200},
        {"label": _("Account"), "fieldname": "zoom_account", "fieldtype": "Link", "options": "Zoom Account", "width": 130},
        {"label": _("Participant"), "fieldname": "display_name", "fieldtype": "Data", "width": 170},
        {"label": _("Email"), "fieldname": "user_email", "fieldtype": "Data", "width": 190},
        {"label": _("Internal"), "fieldname": "internal_user", "fieldtype": "Check", "width": 80},
        {"label": _("Joined"), "fieldname": "join_time", "fieldtype": "Datetime", "width": 160},
        {"label": _("Left"), "fieldname": "leave_time", "fieldtype": "Datetime", "width": 160},
        {"label": _("Minutes"), "fieldname": "minutes", "fieldtype": "Float", "precision": 1, "width": 90},
        {"label": _("Attended %"), "fieldname": "percent", "fieldtype": "Percent", "width": 100},
        {"label": _("Source"), "fieldname": "source", "fieldtype": "Data", "width": 90},
    ]
    conditions = [
        ["join_time", ">=", datetime.combine(getdate(filters.from_date), time.min)],
        ["join_time", "<=", datetime.combine(getdate(filters.to_date), time.max)],
    ]
    for key in ("zoom_account", "meeting_instance", "zoom_meeting"):
        if filters.get(key):
            conditions.append([key, "=", filters.get(key)])
    if filters.external_only:
        conditions.append(["internal_user", "=", 0])

    rows = frappe.get_list(
        "Zoom Participant Session",
        filters=conditions,
        fields=["meeting_instance", "zoom_account", "display_name", "user_email", "internal_user",
                "join_time", "leave_time", "duration_sec", "source"],
        order_by="join_time asc",
        limit_page_length=0,
    )
    instances = {}
    names = list({r.meeting_instance for r in rows})
    for chunk in range(0, len(names), 500):
        for inst in frappe.get_all("Zoom Meeting Instance", filters={"name": ["in", names[chunk:chunk + 500]]},
                                   fields=["name", "topic", "duration_min"]):
            instances[inst.name] = inst
    for r in rows:
        inst = instances.get(r.meeting_instance) or frappe._dict()
        r.topic = inst.topic
        r.minutes = flt(r.duration_sec) / 60
        r.percent = min(r.minutes / flt(inst.duration_min) * 100, 100) if flt(inst.duration_min) else 0
    return columns, rows
