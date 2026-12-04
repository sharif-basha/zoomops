frappe.listview_settings["Zoom Webinar Registrant"] = {
	add_fields: ["status", "attended"],
	get_indicator(doc) {
		const colors = { Approved: "green", Pending: "orange", Denied: "red" };
		return [__(doc.status), colors[doc.status] || "gray", `status,=,${doc.status}`];
	},
	onload(listview) {
		const act = (action) => {
			const names = listview.get_checked_items(true);
			if (!names.length) {
				frappe.msgprint(__("Select registrants first."));
				return;
			}
			frappe.confirm(
				action === "approve"
					? __("Approve {0} registrant(s)? Zoom will email them their join link.", [names.length])
					: __("Deny {0} registrant(s)?", [names.length]),
				() =>
					frappe.call({
						method: "zoomops.api.update_registrants",
						args: { registrants: names, action },
						freeze: true,
						callback: () => listview.refresh(),
					})
			);
		};
		listview.page.add_actions_menu_item(__("Approve in Zoom"), () => act("approve"), false);
		listview.page.add_actions_menu_item(__("Deny in Zoom"), () => act("deny"), false);
	},
};
