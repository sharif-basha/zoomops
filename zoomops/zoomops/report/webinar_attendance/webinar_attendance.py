from datetime import datetime, time

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate


def execute(filters=None):
    filters = frappe._dict(filters or {})
    columns = [
        {"label": _("Run"), "fieldname": "name", "fieldtype": "Link", "options": "Zoom Meeting Instance", "width": 110},
        {"label": _("Webinar"), "fieldname": "zoom_webinar", "fieldtype": "Link", "options": "Zoom Webinar", "width": 110},
        {"label": _("Topic"), "fieldname": "topic", "fieldtype": "Data", "width": 220},
        {"label": _("Account"), "fieldname": "zoom_account", "fieldtype": "Link", "options": "Zoom Account", "width": 130},
        {"label": _("Started"), "fieldname": "actual_start", "fieldtype": "Datetime", "width": 160},
        {"label": _("Duration (min)"), "fieldname": "duration_min", "fieldtype": "Float", "precision": 0, "width": 110},
        {"label": _("Approved Registrants"), "fieldname": "registrants_approved", "fieldtype": "Int", "width": 150},
        {"label": _("Registrants Attended"), "fieldname": "registrants_attended", "fieldtype": "Int", "width": 150},
        {"label": _("No-show %"), "fieldname": "no_show", "fieldtype": "Percent", "width": 100},
        {"label": _("Total Attendees"), "fieldname": "unique_participants", "fieldtype": "Int", "width": 120},
        {"label": _("Peak"), "fieldname": "peak_concurrency", "fieldtype": "Int", "width": 70},
        {"label": _("Avg Time Attended (min)"), "fieldname": "avg_attendance_minutes", "fieldtype": "Float", "precision": 1, "width": 170},
        {"label": _("Avg Attendance %"), "fieldname": "avg_attendance_percent", "fieldtype": "Percent", "width": 130},
    ]
    conditions = [
        ["event_type", "=", "Webinar"],
        ["actual_start", ">=", datetime.combine(getdate(filters.from_date), time.min)],
        ["actual_start", "<=", datetime.combine(getdate(filters.to_date), time.max)],
    ]
    for key in ("zoom_account", "zoom_webinar"):
        if filters.get(key):
            conditions.append([key, "=", filters.get(key)])
    rows = frappe.get_list(
        "Zoom Meeting Instance",
        filters=conditions,
        fields=["name", "zoom_webinar", "topic", "zoom_account", "actual_start", "duration_min",
                "registrants_approved", "registrants_attended", "unique_participants", "peak_concurrency",
                "avg_attendance_minutes", "avg_attendance_percent"],
        order_by="actual_start desc",
        limit_page_length=0,
    )
    for r in rows:
        approved = cint(r.registrants_approved)
        r.no_show = round((1 - cint(r.registrants_attended) / approved) * 100, 1) if approved else 0

    approved = sum(cint(r.registrants_approved) for r in rows)
    attended = sum(cint(r.registrants_attended) for r in rows)
    summary = [
        {"label": _("Webinar runs"), "value": len(rows), "indicator": "Blue", "datatype": "Int"},
        {"label": _("Total attendees"), "value": sum(cint(r.unique_participants) for r in rows), "indicator": "Blue", "datatype": "Int"},
        {"label": _("Overall no-show"), "value": f"{round((1 - attended / approved) * 100, 1) if approved else 0}%",
         "indicator": "Orange", "datatype": "Data"},
    ]
    chart = None
    if rows:
        recent = list(reversed(rows[:15]))
        chart = {
            "data": {
                "labels": [(r.topic or r.name)[:20] for r in recent],
                "datasets": [
                    {"name": _("Approved"), "values": [cint(r.registrants_approved) for r in recent]},
                    {"name": _("Attended"), "values": [cint(r.registrants_attended) for r in recent]},
                ],
            },
            "type": "bar",
            "colors": ["#B0B8C4", "#2D8CFF"],
        }
    return columns, rows, None, chart, summary
