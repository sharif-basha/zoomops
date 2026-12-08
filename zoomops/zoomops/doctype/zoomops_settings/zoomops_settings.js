frappe.ui.form.on("ZoomOps Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Check Storage Folder"), () => {
			if (frm.is_dirty()) return frappe.msgprint(__("Save the settings first."));
			frappe.call({
				method: "zoomops.archive.check_storage",
				freeze: true,
				callback: (r) => {
					frappe.msgprint({ title: __("Storage folder"), message: frappe.utils.escape_html(r.message), indicator: "green" });
					frm.reload_doc();
				},
			});
		}, __("Recording Storage"));
		frm.add_custom_button(__("Copy Existing Recordings"), () => {
			frappe.call({
				method: "zoomops.archive.queue_existing",
				callback: (r) => frappe.msgprint(__("{0} recording files queued. They download in the background, a few at a time.", [r.message])),
			});
		}, __("Recording Storage"));
	},
});
