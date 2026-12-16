frappe.listview_settings["Online Meeting"] = {
	add_fields: ["sync_status", "start_time", "zoom_account", "event_type", "registrants_pending"],
	get_indicator(doc) {
		const map = {
			Pending: ["Pending", "orange"],
			Synced: ["Synced", "green"],
			Failed: ["Failed", "red"],
			Conflict: ["Conflict", "red"],
			Deleted: ["Cancelled", "darkgrey"],
			"Deleted Remotely": ["Deleted in Zoom", "darkgrey"],
			Completed: ["Past", "blue"],
		};
		const [label, color] = map[doc.sync_status] || [doc.sync_status, "gray"];
		return [__(label), color, `sync_status,=,${doc.sync_status}`];
	},
	formatters: {
		event_type(value) {
			const color = value === "Webinar" ? "purple" : "blue";
			return `<span class="indicator-pill ${color}">${__(value || "Meeting")}</span>`;
		},
	},
	onload(listview) {
		const show = (type) => {
			listview.filter_area.remove("event_type");
			if (type) listview.filter_area.add([[listview.doctype, "event_type", "=", type]]);
		};
		listview.page.add_inner_button(__("Meetings"), () => show("Meeting"), __("Show"));
		listview.page.add_inner_button(__("Webinars"), () => show("Webinar"), __("Show"));
		listview.page.add_inner_button(__("Both"), () => show(null), __("Show"));
		listview.page.add_inner_button(__("Calendar"), () => frappe.set_route("List", "Online Meeting", "Calendar"));
		listview.page.add_inner_button(__("Control Room"), () => frappe.set_route("zoom-control-room"));
	},
};
