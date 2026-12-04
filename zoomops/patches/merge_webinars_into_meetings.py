"""Move every Zoom Webinar into Zoom Meeting (event_type = Webinar) and drop the old DocType.

Safe to run more than once; does nothing on sites that never had Zoom Webinar.
Existing audit records are left untouched so the audit hash chain stays valid;
the old -> new name mapping is written as a new audit record instead.
"""
import frappe
from frappe.model.naming import make_autoname


def execute():
    frappe.db.sql("update `tabZoom Meeting` set event_type = 'Meeting' where ifnull(event_type, '') = ''")

    if not frappe.db.table_exists("Zoom Webinar"):
        _drop_old_doctype()
        return

    meeting_cols = set(frappe.db.get_table_columns("Zoom Meeting"))
    mapping = {}
    for w in frappe.db.sql("select * from `tabZoom Webinar` order by creation asc", as_dict=True):
        zoom_id = w.get("zoom_webinar_id")
        existing = zoom_id and frappe.db.get_value("Zoom Meeting", {"zoom_meeting_id": zoom_id, "event_type": "Webinar"})
        if existing:
            mapping[w.name] = existing
            continue
        new_name = make_autoname("ZM-.#####", "Zoom Meeting")
        row = {k: v for k, v in w.items() if k in meeting_cols and k != "name"}
        webinar_type = w.get("webinar_type")
        row.update(
            {
                "name": new_name,
                "event_type": "Webinar",
                "zoom_meeting_id": zoom_id,
                "meeting_type": "Scheduled" if webinar_type in (None, "", "Webinar") else webinar_type,
            }
        )
        cols = list(row)
        frappe.db.sql(
            "insert into `tabZoom Meeting` ({}) values ({})".format(
                ", ".join(f"`{c}`" for c in cols), ", ".join(["%s"] * len(cols))
            ),
            tuple(row[c] for c in cols),
        )
        mapping[w.name] = new_name

    for old, new in mapping.items():
        frappe.db.sql(
            """update `tabZoom Webinar Panelist` set parent = %s, parenttype = 'Zoom Meeting', parentfield = 'panelists'
               where parent = %s and parenttype = 'Zoom Webinar'""",
            (new, old),
        )
        frappe.db.sql(
            """update `tabZoom Webinar Registrant`
               set zoom_webinar = %s, registrant_key = concat(%s, '|', substring_index(registrant_key, '|', -1))
               where zoom_webinar = %s""",
            (new, new, old),
        )
        frappe.db.sql(
            "update `__Auth` set name = %s, doctype = 'Zoom Meeting' where doctype = 'Zoom Webinar' and name = %s",
            (new, old),
        )
        for table in ("Zoom Meeting Instance", "Zoom Participant Session", "Zoom Sync Conflict"):
            if frappe.db.has_column(table, "zoom_webinar"):
                frappe.db.sql(f"update `tab{table}` set zoom_meeting = %s where zoom_webinar = %s", (new, old))
        frappe.db.sql(
            """update `tabComment` set reference_doctype = 'Zoom Meeting', reference_name = %s
               where reference_doctype = 'Zoom Webinar' and reference_name = %s""",
            (new, old),
        )

    # Desk widgets that pointed at the old DocType (setup_desk rebuilds them after migrate)
    frappe.db.sql("delete from `tabWorkspace Link` where link_to = 'Zoom Webinar'")
    frappe.db.sql("delete from `tabWorkspace Shortcut` where link_to = 'Zoom Webinar'")
    frappe.db.sql("update `tabNumber Card` set document_type = 'Zoom Meeting', filters_json = '[]' where document_type = 'Zoom Webinar'")

    if mapping:
        from zoomops.audit import write_audit

        write_audit("Webinars Merged into Zoom Meeting", "Zoom Meeting", None, None,
                    after={"count": len(mapping), "old_to_new": mapping}, origin="System")
    frappe.db.commit()
    _drop_old_doctype()


def _drop_old_doctype():
    if frappe.db.exists("DocType", "Zoom Webinar"):
        try:
            frappe.delete_doc("DocType", "Zoom Webinar", force=True, ignore_missing=True, ignore_permissions=True)
        except Exception:
            # the controller files are gone from the app, so fall back to removing the records directly
            frappe.db.rollback()
            for child in ("DocField", "DocPerm", "DocType Action", "DocType Link", "DocType State"):
                frappe.db.delete(child, {"parent": "Zoom Webinar", "parenttype": "DocType"})
            frappe.db.delete("DocType", {"name": "Zoom Webinar"})
            frappe.db.commit()
    if frappe.db.table_exists("Zoom Webinar"):
        frappe.db.sql_ddl("drop table if exists `tabZoom Webinar`")
    frappe.db.commit()
