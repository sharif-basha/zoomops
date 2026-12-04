frappe.ui.form.on("Zoom Webinar Registrant", {
	refresh(frm) {
		const colors = { Approved: "green", Pending: "orange", Denied: "red" };
		frm.page.set_indicator(__(frm.doc.status), colors[frm.doc.status] || "gray");
		const act = (action) =>
			frappe.call({
				method: "zoomops.api.update_registrants",
				args: { registrants: [frm.doc.name], action },
				freeze: true,
				callback: () => frm.reload_doc(),
			});
		if (frm.doc.status !== "Approved") {
			frm.add_custom_button(__("Approve"), () => act("approve")).addClass("btn-primary");
		}
		if (frm.doc.status !== "Denied") {
			frm.add_custom_button(__("Deny"), () => act("deny"));
		}
	},
});
