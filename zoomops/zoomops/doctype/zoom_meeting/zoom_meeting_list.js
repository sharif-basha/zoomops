frappe.listview_settings["Zoom Meeting"] = {
	add_fields: ["sync_status", "start_time", "zoom_account"],
	get_indicator(doc) {
		const map = {
			Pending: ["Pending", "orange"],
			Synced: ["Synced", "green"],
			Failed: ["Failed", "red"],
			Conflict: ["Conflict", "red"],
			Deleted: ["Cancelled", "darkgrey"],
			"Deleted Remotely": ["Deleted in Zoom", "darkgrey"],
		};
		const [label, color] = map[doc.sync_status] || [doc.sync_status, "gray"];
		return [__(label), color, `sync_status,=,${doc.sync_status}`];
	},
	onload(listview) {
		listview.page.add_inner_button(__("Calendar"), () =>
			frappe.set_route("List", "Zoom Meeting", "Calendar")
		);
	},
};
