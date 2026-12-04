frappe.ui.form.on("Zoom Account", {
	refresh(frm) {
		const colors = {
			Active: "green",
			"Not Connected": "gray",
			"Reauthorization Required": "red",
			Disabled: "darkgrey",
		};
		if (!frm.is_new()) {
			frm.page.set_indicator(__(frm.doc.auth_status), colors[frm.doc.auth_status] || "gray");

			frm.add_custom_button(__("Test Connection"), () => {
				frappe.call({
					method: "zoomops.api.test_connection",
					args: { account: frm.doc.name },
					freeze: true,
					freeze_message: __("Contacting Zoom…"),
					callback(r) {
						if (r.message) {
							const warnings = r.message.warnings || [];
							let message = __("Connected to Zoom. {0} users synced, {1} licensed hosts.", [
								r.message.hosts,
								r.message.licensed_hosts || 0,
							]);
							if (warnings.length) {
								message += "<br><br><b>" + __("But:") + "</b><ul>" +
									warnings.map((w) => `<li>${frappe.utils.escape_html(w)}</li>`).join("") + "</ul>";
							}
							frappe.msgprint({
								title: warnings.length ? __("Connected, with problems") : __("Connected"),
								indicator: warnings.length ? "orange" : "green",
								message,
							});
							frm.reload_doc();
						}
					},
				});
			});

			frm.add_custom_button(
				__("Sync Now"),
				() => {
					frappe.call({
						method: "zoomops.api.sync_account_now",
						args: { account: frm.doc.name },
						callback: () =>
							frappe.show_alert({ message: __("Sync queued"), indicator: "green" }),
					});
				},
				__("Actions")
			);

			frm.add_custom_button(
				__("Backfill Past Meetings (7 days)"),
				() => {
					frappe.call({
						method: "zoomops.api.backfill_account_now",
						args: { account: frm.doc.name, days: 7 },
						callback: () =>
							frappe.show_alert({ message: __("Backfill queued"), indicator: "green" }),
					});
				},
				__("Actions")
			);

			frm.add_custom_button(
				__("Copy Webhook URL"),
				() => frappe.utils.copy_to_clipboard(frm.doc.webhook_url),
				__("Actions")
			);

			frm.add_custom_button(
				__("Meetings"),
				() => frappe.set_route("List", "Zoom Meeting", { zoom_account: frm.doc.name }),
				__("View")
			);
			frm.add_custom_button(
				__("Hosts"),
				() => frappe.set_route("List", "Zoom Host", { zoom_account: frm.doc.name }),
				__("View")
			);
			frm.add_custom_button(
				__("API Log"),
				() => frappe.set_route("List", "Zoom API Log", { zoom_account: frm.doc.name }),
				__("View")
			);
		}

		if (frm.doc.auth_status === "Reauthorization Required" && frm.doc.last_error) {
			frm.dashboard.set_headline_alert(
				`<div class="text-danger">${frappe.utils.escape_html(frm.doc.last_error)}</div>`
			);
		}
	},
});
