"""Creates the ZoomOps workspace, number cards and dashboard charts (idempotent)."""
import json

import frappe

MODULE = "ZoomOps"

NUMBER_CARDS = [
    {
        "label": "Meetings Today",
        "document_type": "Online Meeting",
        "filters": [
            ["Online Meeting", "event_type", "=", "Meeting", False],
            ["Online Meeting", "start_time", "Timespan", "today", False],
            ["Online Meeting", "sync_status", "not in", ["Deleted", "Deleted Remotely"], False],
        ],
        "color": "#2D8CFF",
    },
    {
        "label": "Webinars Today",
        "document_type": "Online Meeting",
        "filters": [
            ["Online Meeting", "event_type", "=", "Webinar", False],
            ["Online Meeting", "start_time", "Timespan", "today", False],
            ["Online Meeting", "sync_status", "not in", ["Deleted", "Deleted Remotely"], False],
        ],
        "color": "#7575FF",
    },
    {
        "label": "Meetings Live Now",
        "document_type": "Meeting Instance",
        "filters": [["Meeting Instance", "status", "=", "Live", False]],
        "color": "#29CD42",
    },
    {
        "label": "Meeting Sync Issues",
        "document_type": "Online Meeting",
        "filters": [["Online Meeting", "sync_status", "in", ["Failed", "Conflict"], False]],
        "color": "#E24C4C",
    },
    {
        "label": "Meeting Accounts Needing Attention",
        "document_type": "Meeting Account",
        "filters": [["Meeting Account", "auth_status", "in", ["Reauthorization Required", "Not Connected"], False]],
        "color": "#ECAD4B",
    },
]

CHARTS = [
    {
        "chart_name": "Meetings Held",
        "chart_type": "Count",
        "document_type": "Meeting Instance",
        "based_on": "actual_start",
        "type": "Line",
        "color": "#2D8CFF",
    },
    {
        "chart_name": "Meeting Minutes",
        "chart_type": "Sum",
        "document_type": "Meeting Usage Daily",
        "based_on": "date",
        "value_based_on": "meeting_minutes",
        "type": "Bar",
        "color": "#7575FF",
    },
]

SHORTCUTS = [
    {"label": "Control Room", "type": "Page", "link_to": "zoom-control-room", "color": "Orange"},
    {"label": "New Meeting", "type": "URL", "url": "/app/online-meeting/new?event_type=Meeting", "color": "Blue"},
    {"label": "Meetings & Webinars", "type": "DocType", "link_to": "Online Meeting", "doc_view": "List", "color": "Grey"},
    {"label": "Calendar", "type": "DocType", "link_to": "Online Meeting", "doc_view": "Calendar", "color": "Grey"},
    {"label": "New Webinar", "type": "URL", "url": "/app/online-meeting/new?event_type=Webinar", "color": "Purple"},
    {"label": "Webinars", "type": "URL", "url": "/app/online-meeting?event_type=Webinar", "color": "Grey"},
    {"label": "Meeting Instances", "type": "DocType", "link_to": "Meeting Instance", "doc_view": "List", "color": "Grey"},
]

CARDS = [
    ("Meetings", [
        ("Page", "zoom-control-room", "Meetings Control Room"),
        ("DocType", "Online Meeting"),
        ("DocType", "Meeting Instance"),
        ("DocType", "Meeting Recording"),
        ("DocType", "Meeting Sync Conflict"),
    ]),
    ("Webinars", [
        ("DocType", "Webinar Registrant", "Webinar Registrants"),
        ("Report", "Webinar Attendance"),
    ]),
    ("Attendance & Usage", [
        ("Report", "Account Usage Summary"),
        ("Report", "Meeting Attendance Detail"),
        ("Report", "Host Activity"),
        ("DocType", "Meeting Participant Session"),
        ("DocType", "Meeting Usage Daily"),
    ]),
    ("Setup", [
        ("DocType", "Meeting Account"),
        ("DocType", "Meeting Host"),
        ("DocType", "ZoomOps Settings"),
        ("Report", "Sync Health"),
    ]),
    ("Compliance", [
        ("DocType", "Meeting Audit Trail"),
        ("DocType", "Meeting API Log"),
        ("DocType", "Meeting Webhook Event"),
    ]),
]


def _make_number_cards():
    for card in NUMBER_CARDS:
        values = {
            "label": card["label"],
            "type": "Document Type",
            "function": "Count",
            "document_type": card["document_type"],
            "filters_json": json.dumps(card["filters"]),
            "is_public": 1,
            "show_percentage_stats": 0,
            "module": MODULE,
            "color": card["color"],
        }
        if frappe.db.exists("Number Card", card["label"]):
            doc = frappe.get_doc("Number Card", card["label"])
            doc.update(values)
            doc.save(ignore_permissions=True)
        else:
            frappe.get_doc({"doctype": "Number Card", "name": card["label"], **values}).insert(ignore_permissions=True)


def _make_charts():
    for chart in CHARTS:
        values = {
            "chart_name": chart["chart_name"],
            "chart_type": chart["chart_type"],
            "document_type": chart["document_type"],
            "based_on": chart["based_on"],
            "value_based_on": chart.get("value_based_on"),
            "timespan": "Last Month",
            "time_interval": "Daily",
            "timeseries": 1,
            "type": chart["type"],
            "filters_json": "[]",
            "is_public": 1,
            "module": MODULE,
            "color": chart["color"],
        }
        if frappe.db.exists("Dashboard Chart", chart["chart_name"]):
            doc = frappe.get_doc("Dashboard Chart", chart["chart_name"])
            doc.update(values)
            doc.save(ignore_permissions=True)
        else:
            frappe.get_doc({"doctype": "Dashboard Chart", **values}).insert(ignore_permissions=True)


def _block(kind, data, idx):
    return {"id": f"zoomops{idx:03d}", "type": kind, "data": data}


def _make_workspace():
    blocks, i = [], 0

    def add(kind, data):
        nonlocal i
        i += 1
        blocks.append(_block(kind, data, i))

    add("header", {"text": '<span class="h4"><b>Zoom at a glance</b></span>', "col": 12})
    for card in NUMBER_CARDS:
        add("number_card", {"number_card_name": card["label"], "col": 4 if len(NUMBER_CARDS) % 4 else 3})
    add("spacer", {"col": 12})
    for sc in SHORTCUTS:
        add("shortcut", {"shortcut_name": sc["label"], "col": 3})
    add("spacer", {"col": 12})
    for chart in CHARTS:
        add("chart", {"chart_name": chart["chart_name"], "col": 6})
    add("header", {"text": '<span class="h4"><b>Reports & Setup</b></span>', "col": 12})
    for label, _links in CARDS:
        add("card", {"card_name": label, "col": 4})

    links = []
    for label, items in CARDS:
        links.append({"type": "Card Break", "label": label, "link_count": len(items)})
        for item in items:
            link_type, link_to = item[0], item[1]
            links.append(
                {
                    "type": "Link",
                    "label": item[2] if len(item) > 2 else link_to,
                    "link_type": link_type,
                    "link_to": link_to,
                    "is_query_report": 1 if link_type == "Report" else 0,
                    "onboard": 0,
                }
            )

    shortcuts = []
    for sc in SHORTCUTS:
        row = {"label": sc["label"], "type": sc["type"], "color": sc.get("color")}
        if sc["type"] == "URL":
            row["url"] = sc["url"]
        else:
            row["link_to"] = sc["link_to"]
            row["doc_view"] = sc.get("doc_view", "")
        shortcuts.append(row)

    values = {
        "label": "ZoomOps",
        "title": "ZoomOps",
        "module": MODULE,
        "public": 1,
        "icon": "users",
        "content": json.dumps(blocks),
    }
    if frappe.db.exists("Workspace", "ZoomOps"):
        ws = frappe.get_doc("Workspace", "ZoomOps")
        ws.update(values)
        ws.set("links", [])
        ws.set("shortcuts", [])
        ws.set("number_cards", [])
        ws.set("charts", [])
    else:
        ws = frappe.get_doc({"doctype": "Workspace", "name": "ZoomOps", **values})
    for row in links:
        ws.append("links", row)
    for row in shortcuts:
        ws.append("shortcuts", row)
    for card in NUMBER_CARDS:
        ws.append("number_cards", {"number_card_name": card["label"], "label": card["label"]})
    for chart in CHARTS:
        ws.append("charts", {"chart_name": chart["chart_name"], "label": chart["chart_name"]})
    ws.flags.ignore_permissions = True
    if frappe.db.exists("Workspace", "ZoomOps"):
        ws.save()
    else:
        ws.insert()


LEGACY_WIDGETS = {  # names before 2.0; replaced by the cards and charts above
    "Number Card": ["Zoom Meetings Today", "Zoom Webinars Today", "Zoom Meetings Live Now", "Zoom Sync Issues",
                    "Zoom Accounts Needing Attention"],
    "Dashboard Chart": ["Zoom Meetings Held", "Zoom Meeting Minutes"],
}


def _remove_legacy_widgets():
    for doctype, names in LEGACY_WIDGETS.items():
        for name in names:
            if frappe.db.exists(doctype, name):
                frappe.delete_doc(doctype, name, ignore_permissions=True, force=True)


def setup_desk():
    try:
        _make_number_cards()
        _make_charts()
        _make_workspace()
        _remove_legacy_widgets()
    except Exception:
        # Desk widgets are a convenience; never block install or migrate on them.
        frappe.log_error(title="ZoomOps: could not create workspace widgets")
