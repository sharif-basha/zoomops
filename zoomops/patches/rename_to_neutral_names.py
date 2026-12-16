"""ZoomOps 2.0: give the records platform-neutral names (all data is kept).

Runs before the new DocType definitions are loaded (pre_model_sync). frappe.rename_doc renames each
table and updates every link, child-table parent and Link-to-DocType value (versions, comments,
user permissions, number cards, audit trail references) to the new name.
"""
import frappe

from zoomops.legacy import RENAMES


def execute():
    for old, new in RENAMES:
        if frappe.db.exists("DocType", old) and not frappe.db.exists("DocType", new):
            frappe.rename_doc("DocType", old, new, force=True)
            frappe.db.commit()
    frappe.clear_cache()
