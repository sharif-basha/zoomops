from datetime import datetime, time

import frappe
from frappe import _
from frappe.utils import getdate


def execute(filters=None):
    filters = frappe._dict(filters or {})
    columns = [
        {"label": _("Host"), "fieldname": "host", "fieldtype": "Link", "options": "Meeting Host", "width": 150},
        {"label": _("Name"), "fieldname": "display_name", "fieldtype": "Data", "width": 170},
        {"label": _("Email"), "fieldname": "email", "fieldtype": "Data", "width": 190},
        {"label": _("Account"), "fieldname": "zoom_account", "fieldtype": "Link", "options": "Meeting Account", "width": 140},
        {"label": _("Licence"), "fieldname": "user_type", "fieldtype": "Data", "width": 90},
        {"label": _("Meetings Hosted"), "fieldname": "meetings", "fieldtype": "Int", "width": 130},
        {"label": _("Minutes Hosted"), "fieldname": "minutes", "fieldtype": "Float", "precision": 0, "width": 120},
        {"label": _("Attendees (sum)"), "fieldname": "participants", "fieldtype": "Int", "width": 120},
        {"label": _("Last Meeting"), "fieldname": "last_meeting", "fieldtype": "Datetime", "width": 160},
    ]
    allowed = frappe.get_list("Meeting Account", pluck="name")
    if filters.zoom_account:
        allowed = [a for a in allowed if a == filters.zoom_account]
    if not allowed:
        return columns, []
    data = frappe.db.sql(
        """select h.name as host, h.display_name, h.email, h.zoom_account, h.user_type,
                  count(i.name) as meetings,
                  coalesce(sum(i.duration_min), 0) as minutes,
                  coalesce(sum(i.unique_participants), 0) as participants,
                  max(i.actual_start) as last_meeting
           from `tabMeeting Host` h
           left join `tabMeeting Instance` i
             on i.host = h.name and i.actual_start between %(start)s and %(end)s
           where h.zoom_account in %(accounts)s
           group by h.name, h.display_name, h.email, h.zoom_account, h.user_type
           order by meetings desc, h.display_name asc""",
        {
            "start": datetime.combine(getdate(filters.from_date), time.min),
            "end": datetime.combine(getdate(filters.to_date), time.max),
            "accounts": tuple(allowed),
        },
        as_dict=True,
    )
    idle = len([d for d in data if d.user_type == "Licensed" and not d.meetings])
    summary = [
        {"label": _("Licensed hosts with no meetings"), "value": idle, "indicator": "Orange" if idle else "Green", "datatype": "Int"},
    ]
    return columns, data, None, None, summary
