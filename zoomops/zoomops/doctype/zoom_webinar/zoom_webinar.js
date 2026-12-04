const ZOOMOPS_WEBINAR_COLORS = {
	Pending: "orange",
	Synced: "green",
	Failed: "red",
	Conflict: "red",
	Deleted: "darkgrey",
	"Deleted Remotely": "darkgrey",
};

frappe.ui.form.on("Zoom Webinar", {
	setup(frm) {
		frm.set_query("host", () => ({
			filters: { zoom_account: frm.doc.zoom_account || "" },
		}));
	},

	refresh(frm) {
		if (!frm.is_new()) {
			frm.page.set_indicator(
				__(frm.doc.sync_status),
				ZOOMOPS_WEBINAR_COLORS[frm.doc.sync_status] || "gray"
			);
		}
		const tz = (frappe.boot.time_zone && (frappe.boot.time_zone.user || frappe.boot.time_zone.system)) || frappe.boot.sysdefaults.time_zone;
		if (tz) {
			frm.set_df_property("start_time", "description", __("Enter the time in {0}. Zoom receives the same moment in time.", [`<b>${tz}</b>`]));
		}
		zoomops_webinar.add_buttons(frm);
		zoomops_webinar.show_alerts(frm);
		zoomops_webinar.poll_while_pending(frm);

		const locked = ["Deleted", "Deleted Remotely"].includes(frm.doc.sync_status);
		if (locked) {
			frm.set_read_only();
			frm.disable_save();
		}
	},

	zoom_account(frm) {
		frm.set_value("host", null);
		if (!frm.doc.zoom_account) return;
		frappe.db
			.get_list("Zoom Host", {
				filters: { zoom_account: frm.doc.zoom_account, webinar_licence: 1 },
				fields: ["name"],
				limit: 2,
			})
			.then((hosts) => {
				if (hosts.length === 1) frm.set_value("host", hosts[0].name);
			});
	},
});

const zoomops_webinar = {
	call(method, args, done) {
		frappe.call({ method: `zoomops.api.${method}`, args, callback: (r) => done && done(r.message) });
	},

	add_buttons(frm) {
		const doc = frm.doc;
		const dt = "Zoom Webinar";
		const deleted = ["Deleted", "Deleted Remotely"].includes(doc.sync_status);

		if (frm.is_new() || !doc.zoom_webinar_id) {
			frm.add_custom_button(__("Find Free Account"), () => this.find_free_account(frm));
		}
		if (frm.is_new()) return;

		if (doc.zoom_webinar_id && !deleted) {
			frm.add_custom_button(__("Start Webinar"), () => {
				this.call("get_start_url", { meeting: doc.name, doctype: dt }, (url) => {
					if (url) window.open(url, "_blank");
				});
			}).addClass("btn-primary");

			frm.add_custom_button(
				__("Copy Attendee Join Link"),
				() => frappe.utils.copy_to_clipboard(doc.join_url),
				__("Actions")
			);
			if (doc.registration_url) {
				frm.add_custom_button(
					__("Copy Registration Link"),
					() => frappe.utils.copy_to_clipboard(doc.registration_url),
					__("Actions")
				);
			}
		}

		if (doc.zoom_webinar_id && doc.approval_type !== "No Registration") {
			frm.add_custom_button(
				__("View Registrants"),
				() => frappe.set_route("List", "Zoom Webinar Registrant", { zoom_webinar: doc.name }),
				__("Registrants")
			);
			frm.add_custom_button(
				__("Refresh from Zoom"),
				() =>
					this.call("sync_webinar_registrants", { webinar: doc.name }, (count) => {
						frappe.show_alert({ message: __("{0} registrants synced", [count || 0]), indicator: "green" });
						frm.reload_doc();
					}),
				__("Registrants")
			);
			if (!deleted) {
				frm.add_custom_button(__("Add Registrant"), () => this.add_registrant(frm), __("Registrants"));
			}
		}

		if (!deleted) {
			frm.add_custom_button(
				__("Sync Now"),
				() =>
					this.call("sync_meeting_now", { meeting: doc.name, doctype: dt }, () => {
						frappe.show_alert({ message: __("Sync queued"), indicator: "green" });
						setTimeout(() => frm.reload_doc(), 3000);
					}),
				__("Actions")
			);
			frm.add_custom_button(
				__("Cancel in Zoom"),
				() =>
					frappe.confirm(
						__("Cancel this webinar in Zoom? Registrants and panelists will no longer be able to join."),
						() =>
							this.call("cancel_meeting", { meeting: doc.name, doctype: dt }, () => {
								frappe.show_alert({ message: __("Cancellation queued"), indicator: "orange" });
								setTimeout(() => frm.reload_doc(), 3000);
							})
					),
				__("Actions")
			);
		}

		if (doc.sync_status === "Conflict") {
			frm.add_custom_button(__("Resolve Conflict"), () => {
				frappe.db
					.get_value("Zoom Sync Conflict", { zoom_webinar: doc.name, status: "Open" }, "name")
					.then((r) => {
						if (r.message && r.message.name) frappe.set_route("Form", "Zoom Sync Conflict", r.message.name);
					});
			}).addClass("btn-danger");
		}

		frm.add_custom_button(
			__("Runs & Attendance"),
			() => frappe.set_route("List", "Zoom Meeting Instance", { zoom_webinar: doc.name }),
			__("View")
		);
		frm.add_custom_button(
			__("Audit Trail"),
			() =>
				frappe.set_route("List", "Zoom Audit Trail", {
					reference_doctype: dt,
					reference_name: doc.name,
				}),
			__("View")
		);
	},

	add_registrant(frm) {
		const d = new frappe.ui.Dialog({
			title: __("Add Registrant"),
			fields: [
				{ fieldname: "email", label: __("Email"), fieldtype: "Data", options: "Email", reqd: 1 },
				{ fieldname: "first_name", label: __("First Name"), fieldtype: "Data", reqd: 1 },
				{ fieldname: "last_name", label: __("Last Name"), fieldtype: "Data" },
			],
			primary_action_label: __("Register"),
			primary_action: (values) => {
				this.call("add_registrant", { webinar: frm.doc.name, ...values }, (join_url) => {
					d.hide();
					frappe.msgprint({
						title: __("Registered"),
						indicator: "green",
						message: join_url
							? __("Personal join link: {0}", [`<a href="${encodeURI(join_url)}" target="_blank">${frappe.utils.escape_html(join_url)}</a>`])
							: __("Registration submitted."),
					});
					frm.reload_doc();
				});
			},
		});
		d.show();
	},

	show_alerts(frm) {
		const doc = frm.doc;
		const esc = frappe.utils.escape_html;
		if (doc.sync_status === "Failed" && doc.sync_error) {
			frm.dashboard.set_headline_alert(
				`<div class="text-danger">${__("Zoom rejected the last change")}: ${esc(doc.sync_error)}</div>`
			);
		} else if (doc.sync_status === "Conflict") {
			frm.dashboard.set_headline_alert(
				`<div class="text-danger">${__("This webinar was changed in both Desk and Zoom. Resolve the conflict to continue syncing.")}</div>`
			);
		} else if (doc.sync_status === "Pending" && !frm.is_new()) {
			frm.dashboard.set_headline_alert(
				`<div class="text-warning">${__("Sending changes to Zoom…")}${doc.sync_error ? " " + esc(doc.sync_error) : ""}</div>`
			);
		} else if (doc.registration_url) {
			frm.dashboard.set_headline_alert(
				`${__("Registration link")}: <a href="${encodeURI(doc.registration_url)}" target="_blank" rel="noopener">${esc(doc.registration_url)}</a>
				 &nbsp;·&nbsp; ${__("Registrants")}: <b>${doc.registrants_total || 0}</b>
				 ${doc.registrants_pending ? `&nbsp;·&nbsp; <span class="text-warning">${__("Awaiting approval")}: <b>${doc.registrants_pending}</b></span>` : ""}`
			);
		} else if (doc.join_url) {
			frm.dashboard.set_headline_alert(
				`${__("Attendee join link")}: <a href="${encodeURI(doc.join_url)}" target="_blank" rel="noopener">${esc(doc.join_url)}</a>`
			);
		}
	},

	poll_while_pending(frm) {
		if (frm.is_new() || frm.doc.sync_status !== "Pending") return;
		frm.__zoomops_polls = (frm.__zoomops_polls || 0) + 1;
		if (frm.__zoomops_polls > 6) return;
		setTimeout(() => {
			if (!frm.is_dirty() && frm.doc.sync_status === "Pending") frm.reload_doc();
		}, 4000);
	},

	find_free_account(frm) {
		if (!frm.doc.start_time) {
			frappe.msgprint(__("Set the Start Time and Duration first."));
			return;
		}
		this.call(
			"get_availability",
			{
				start_time: frm.doc.start_time,
				duration: frm.doc.duration || 60,
				exclude: frm.is_new() ? "" : frm.doc.name,
				kind: "webinar",
			},
			(rows) => {
				rows = rows || [];
				if (!rows.length) {
					frappe.msgprint(
						__("No hosts are marked as having a webinar licence. Open Zoom Host and tick <b>Has Webinar Licence</b> for hosts with the Zoom Webinars add-on.")
					);
					return;
				}
				const esc = frappe.utils.escape_html;
				const d = new frappe.ui.Dialog({
					title: __("Free webinar hosts for this time"),
					size: "large",
					fields: [{ fieldtype: "HTML", fieldname: "list" }],
				});
				const html = rows
					.map((row, i) => {
						const status = row.busy
							? `<span class="indicator-pill red">${__("Busy")}: ${esc(row.clash || "")}</span>`
							: `<span class="indicator-pill green">${__("Free")}</span>`;
						const btn = row.busy ? "" : `<button class="btn btn-xs btn-primary" data-idx="${i}">${__("Use")}</button>`;
						return `<tr><td>${esc(row.account)}</td><td>${esc(row.host_name || row.host)}</td><td>${status}</td><td class="text-right">${btn}</td></tr>`;
					})
					.join("");
				d.fields_dict.list.$wrapper.html(
					`<table class="table table-sm"><thead><tr><th>${__("Account")}</th><th>${__("Host")}</th><th>${__("Status")}</th><th></th></tr></thead><tbody>${html}</tbody></table>`
				);
				d.fields_dict.list.$wrapper.on("click", "button[data-idx]", async function () {
					const row = rows[$(this).data("idx")];
					await frm.set_value("zoom_account", row.account);
					await frm.set_value("host", row.host);
					d.hide();
				});
				d.show();
			}
		);
	},
};
