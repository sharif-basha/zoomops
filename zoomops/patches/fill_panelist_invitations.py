"""Fill the new 'Full Invitation' on panelist rows that already have a join link."""
import frappe


def execute():
    from zoomops.webinars import panelist_invitation

    parents = frappe.get_all(
        "Zoom Webinar Panelist",
        filters={"parenttype": "Zoom Meeting", "join_url": ["is", "set"]},
        pluck="parent",
        distinct=True,
    )
    for name in parents:
        doc = frappe.get_doc("Zoom Meeting", name)
        for row in doc.panelists:
            if row.join_url and not row.get("invitation"):
                frappe.db.set_value("Zoom Webinar Panelist", row.name, "invitation",
                                    panelist_invitation(doc, row), update_modified=False)
    frappe.db.commit()
