import frappe
from frappe import _
from frappe.utils import flt


def execute(filters=None):
    filters = frappe._dict(filters or {})
    columns = [
        {"label": _("Meeting Account"), "fieldname": "zoom_account", "fieldtype": "Link", "options": "Meeting Account", "width": 180},
        {"label": _("Meetings"), "fieldname": "meetings", "fieldtype": "Int", "width": 100},
        {"label": _("Meeting Minutes"), "fieldname": "minutes", "fieldtype": "Float", "precision": 0, "width": 130},
        {"label": _("Avg Duration (min)"), "fieldname": "avg_duration", "fieldtype": "Float", "precision": 1, "width": 140},
        {"label": _("Attendees (sum)"), "fieldname": "participants", "fieldtype": "Int", "width": 130},
        {"label": _("Participant Minutes"), "fieldname": "participant_minutes", "fieldtype": "Float", "precision": 0, "width": 150},
        {"label": _("Avg Attendance %"), "fieldname": "attendance", "fieldtype": "Percent", "width": 140},
        {"label": _("Peak Active Hosts / Day"), "fieldname": "hosts", "fieldtype": "Int", "width": 170},
    ]
    allowed = frappe.get_list("Meeting Account", pluck="name")
    if filters.zoom_account:
        allowed = [a for a in allowed if a == filters.zoom_account]
    if not allowed:
        return columns, []

    data = frappe.db.sql(
        """select zoom_account,
                  sum(meetings_held) as meetings,
                  sum(meeting_minutes) as minutes,
                  sum(participants) as participants,
                  sum(participant_minutes) as participant_minutes,
                  avg(nullif(avg_attendance_percent, 0)) as attendance,
                  max(active_hosts) as hosts
           from `tabMeeting Usage Daily`
           where date between %(from_date)s and %(to_date)s and zoom_account in %(accounts)s
           group by zoom_account
           order by minutes desc""",
        {"from_date": filters.from_date, "to_date": filters.to_date, "accounts": tuple(allowed)},
        as_dict=True,
    )
    for row in data:
        row.avg_duration = flt(row.minutes) / row.meetings if row.meetings else 0
        row.attendance = flt(row.attendance, 1)

    chart = {
        "data": {
            "labels": [d.zoom_account for d in data],
            "datasets": [{"name": _("Meeting Minutes"), "values": [flt(d.minutes) for d in data]}],
        },
        "type": "bar",
        "colors": ["#2D8CFF"],
    }
    total_meetings = sum(d.meetings or 0 for d in data)
    total_minutes = sum(flt(d.minutes) for d in data)
    summary = [
        {"label": _("Meetings"), "value": total_meetings, "indicator": "Blue", "datatype": "Int"},
        {"label": _("Meeting Hours"), "value": round(total_minutes / 60, 1), "indicator": "Blue", "datatype": "Float"},
        {"label": _("Accounts Used"), "value": len([d for d in data if d.meetings]), "indicator": "Green", "datatype": "Int"},
    ]
    return columns, data, None, chart, summary
