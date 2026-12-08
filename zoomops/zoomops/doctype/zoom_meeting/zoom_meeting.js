const ZOOMOPS_SYNC_COLORS = {
	Pending: "orange",
	Synced: "green",
	Failed: "red",
	Conflict: "red",
	Deleted: "darkgrey",
	"Deleted Remotely": "darkgrey",
	Completed: "blue",
};

frappe.ui.form.on("Zoom Meeting", {
	setup(frm) {
		frm.set_query("host", () => {
			const filters = { zoom_account: frm.doc.zoom_account || "" };
			if (frm.doc.event_type === "Webinar") filters.webinar_licence = 1;
			return { filters };
		});
	},

	onload(frm) {
		// /app/zoom-meeting/new?event_type=Webinar opens a new webinar
		if (frm.is_new()) {
			const wanted = frappe.utils.get_url_arg("event_type");
			if (["Meeting", "Webinar"].includes(wanted) && frm.doc.event_type !== wanted) {
				frm.set_value("event_type", wanted);
			}
		}
	},

	refresh(frm) {
		const z = zoomops_session;
		if (!frm.is_new()) {
			frm.page.set_indicator(__(frm.doc.sync_status), ZOOMOPS_SYNC_COLORS[frm.doc.sync_status] || "gray");
		}
		const tz = (frappe.boot.time_zone && (frappe.boot.time_zone.user || frappe.boot.time_zone.system)) || frappe.boot.sysdefaults.time_zone;
		if (tz) {
			frm.set_df_property("start_time", "description", __("Enter the time in {0}. Zoom receives the same moment in time.", [`<b>${tz}</b>`]));
		}
		z.set_titles(frm);
		z.render_panelists(frm);
		z.add_buttons(frm);
		z.show_alerts(frm);
		z.poll_while_pending(frm);

		const locked = ["Deleted", "Deleted Remotely", "Completed"].includes(frm.doc.sync_status);
		if (frm.doc.sync_status === "Completed") {
			frm.dashboard.set_headline_alert(`<div class="text-muted">${__("Past session imported from Zoom's history. It can't be edited.")}</div>`);
		}
		if (locked) {
			frm.set_read_only();
			frm.disable_save();
		}
	},

	event_type(frm) {
		if (frm.doc.event_type === "Webinar" && frm.doc.meeting_type === "Instant") {
			frm.set_value("meeting_type", "Scheduled");
		}
		zoomops_session.set_titles(frm);
		// a host chosen for a meeting may not have a webinar licence
		if (frm.doc.zoom_account) zoomops_session.pick_single_host(frm, true);
		frm.refresh(); // show or hide the webinar-only buttons (Panelists, Registrants)
	},

	zoom_account(frm) {
		zoomops_session.pick_single_host(frm, true);
	},
});

frappe.ui.form.on("Zoom Webinar Panelist", {
	panelist_name: (frm) => zoomops_session.render_panelists(frm),
	email: (frm) => zoomops_session.render_panelists(frm),
	panelists_remove: (frm) => zoomops_session.render_panelists(frm),
	panelists_add: (frm) => zoomops_session.render_panelists(frm),
});

const zoomops_session = {
	is_webinar(frm) {
		return frm.doc.event_type === "Webinar";
	},

	label(frm) {
		return this.is_webinar(frm) ? __("Webinar") : __("Meeting");
	},

	set_titles(frm) {
		const web = this.is_webinar(frm);
		frm.set_df_property("meeting_type", "options", web
			? ["Scheduled", "Recurring (Fixed Time)", "Recurring (No Fixed Time)"]
			: ["Scheduled", "Recurring (Fixed Time)", "Recurring (No Fixed Time)", "Instant"]);
		frm.set_df_property("host", "description", web ? __("Only hosts marked with a Zoom Webinars licence are listed.") : "");
		frm.set_df_property("join_url", "label", web ? __("Attendee Join URL") : __("Join URL"));
	},

	pick_single_host(frm, reset) {
		if (reset) frm.set_value("host", null);
		if (!frm.doc.zoom_account) return;
		const filters = { zoom_account: frm.doc.zoom_account, user_type: "Licensed" };
		if (this.is_webinar(frm)) filters.webinar_licence = 1;
		frappe.db.get_list("Zoom Host", { filters, fields: ["name"], limit: 2 }).then((hosts) => {
			if (hosts.length === 1) frm.set_value("host", hosts[0].name);
		});
	},

	call(method, args, done, opts = {}) {
		frappe.call({ method: `zoomops.api.${method}`, args, freeze: opts.freeze, callback: (r) => done && done(r.message) });
	},

	add_buttons(frm) {
		const doc = frm.doc;
		const web = this.is_webinar(frm);
		const deleted = ["Deleted", "Deleted Remotely", "Completed"].includes(doc.sync_status);

		if (frm.is_new() || !doc.zoom_meeting_id) {
			frm.add_custom_button(__("Find Free Account"), () => this.find_free_account(frm));
		}
		if (web && !deleted) {
			frm.add_custom_button(__("Import Panelists…"), () => this.import_panelists(frm), __("Panelists"));
			frm.add_custom_button(__("Download Template"), () => this.panelist_template(), __("Panelists"));
			if ((doc.panelists || []).some((r) => r.join_url)) {
				frm.add_custom_button(
					__("Copy Panelist Invitations"),
					() =>
						this.call("get_panelist_invitations", { webinar: doc.name }, (text) => {
							if (!text) return;
							frappe.utils.copy_to_clipboard(text);
							const d = new frappe.ui.Dialog({
								title: __("Panelist invitations (copied)"),
								size: "large",
								fields: [{ fieldname: "text", fieldtype: "Code", read_only: 1, default: text }],
							});
							d.show();
						}),
					__("Panelists")
				);
			}
		}
		if (frm.is_new()) return;

		if (doc.zoom_meeting_id && !deleted) {
			frm.add_custom_button(web ? __("Start Webinar") : __("Start Meeting"), () => {
				this.call("get_start_url", { meeting: doc.name }, (url) => url && window.open(url, "_blank"));
			}).addClass("btn-primary");

			frm.add_custom_button(
				web ? __("Copy Attendee Join Link") : __("Copy Join Link"),
				() => frappe.utils.copy_to_clipboard(doc.join_url),
				__("Actions")
			);
			if (web && doc.registration_url) {
				frm.add_custom_button(__("Copy Registration Link"), () => frappe.utils.copy_to_clipboard(doc.registration_url), __("Actions"));
			}
			if (!web) {
				frm.add_custom_button(
					__("Copy Invitation"),
					() => this.call("get_invitation", { meeting: doc.name }, (text) => text && frappe.utils.copy_to_clipboard(text)),
					__("Actions")
				);
			}
		}

		if (web && doc.zoom_meeting_id && doc.approval_type !== "No Registration") {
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
					}, { freeze: true }),
				__("Registrants")
			);
			if (!deleted) frm.add_custom_button(__("Add Registrant"), () => this.add_registrant(frm), __("Registrants"));
		}

		if (doc.zoom_meeting_id && !["Deleted", "Deleted Remotely"].includes(doc.sync_status)) {
			frm.add_custom_button(
				__("Check in Zoom"),
				() =>
					this.call("check_in_zoom", { meeting: doc.name }, (result) => {
						const msg = {
							deleted: __("Zoom no longer has this {0}. It is now marked as deleted in Zoom.", [this.label(frm).toLowerCase()]),
							converted: __("Zoom converted this between meeting and webinar. This record now follows it (see the Activity log below)."),
							exists: __("Still exists in Zoom; details refreshed."),
							pending: __("Still exists in Zoom. Your unsaved Desk changes are being sent."),
						}[result];
						frappe.show_alert({ message: msg || result, indicator: result === "deleted" ? "orange" : "green" });
						frm.reload_doc();
					}, { freeze: true }),
				__("Actions")
			);
		}

		if (!deleted) {
			frm.add_custom_button(
				__("Sync Now"),
				() =>
					this.call("sync_meeting_now", { meeting: doc.name }, () => {
						frappe.show_alert({ message: __("Sync queued"), indicator: "green" });
						setTimeout(() => frm.reload_doc(), 3000);
					}),
				__("Actions")
			);
			frm.add_custom_button(
				__("Cancel in Zoom"),
				() =>
					frappe.confirm(
						web
							? __("Cancel this webinar in Zoom? Registrants and panelists will no longer be able to join.")
							: __("Cancel this meeting in Zoom? Attendees will no longer be able to join."),
						() =>
							this.call("cancel_meeting", { meeting: doc.name }, () => {
								frappe.show_alert({ message: __("Cancellation queued"), indicator: "orange" });
								setTimeout(() => frm.reload_doc(), 3000);
							})
					),
				__("Actions")
			);
		}

		if (doc.sync_status === "Conflict") {
			frm.add_custom_button(__("Resolve Conflict"), () => {
				frappe.db.get_value("Zoom Sync Conflict", { zoom_meeting: doc.name, status: "Open" }, "name").then((r) => {
					if (r.message && r.message.name) frappe.set_route("Form", "Zoom Sync Conflict", r.message.name);
				});
			}).addClass("btn-danger");
		}

		frm.add_custom_button(
			__("Runs & Attendance"),
			() => frappe.set_route("List", "Zoom Meeting Instance", { zoom_meeting: doc.name }),
			__("View")
		);
		frm.add_custom_button(
			__("Audit Trail"),
			() => frappe.set_route("List", "Zoom Audit Trail", { reference_doctype: "Zoom Meeting", reference_name: doc.name }),
			__("View")
		);
	},

	render_panelists(frm) {
		const field = frm.get_field("panelists_html");
		if (!field) return;
		const rows = (frm.doc.panelists || []).filter((r) => r.email);
		if (!this.is_webinar(frm) || !rows.length) {
			field.$wrapper.empty();
			return;
		}
		const esc = frappe.utils.escape_html;
		const cards = rows.map((r, i) => `
			<div class="zp-card">
				<div class="zp-head">
					<div>
						<div class="zp-name">${esc(r.panelist_name || r.email)}</div>
						<div class="zp-email">${esc(r.email)}</div>
					</div>
					<div class="zp-actions">
						${r.join_url ? `<button class="btn btn-xs btn-default" data-copy="link" data-idx="${i}">${__("Copy link")}</button>` : ""}
						${r.join_url ? `<button class="btn btn-xs btn-default" data-copy="invite" data-idx="${i}">${__("Copy invitation")}</button>` : ""}
					</div>
				</div>
				${r.join_url
					? `<div class="zp-label">${__("Panelist join link")}</div>
					   <a class="zp-link" href="${encodeURI(r.join_url)}" target="_blank" rel="noopener">${esc(r.join_url)}</a>`
					: `<div class="zp-pending">${__("The personal link appears here after you save and the webinar is synced with Zoom.")}</div>`}
			</div>`).join("");
		field.$wrapper.html(`
			<style>
				.zp-wrap { display: grid; gap: 10px; margin-top: 8px; }
				.zp-card { border: 1px solid var(--border-color); border-radius: 8px; padding: 12px 14px; background: var(--card-bg); }
				.zp-head { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; }
				.zp-name { font-weight: 600; color: var(--heading-color); }
				.zp-email { color: var(--text-muted); font-size: 12px; }
				.zp-actions { display: flex; gap: 6px; flex-shrink: 0; }
				.zp-label { margin-top: 10px; font-size: 11px; color: var(--text-muted); text-transform: uppercase; letter-spacing: .04em; }
				.zp-link { display: block; margin-top: 2px; word-break: break-all; white-space: normal; line-height: 1.5; }
				.zp-pending { margin-top: 8px; color: var(--text-muted); font-size: 12px; }
			</style>
			<div class="zp-wrap">${cards}</div>`);
		field.$wrapper.off("click.zp").on("click.zp", "button[data-copy]", function () {
			const r = rows[$(this).data("idx")];
			const kind = $(this).data("copy");
			frappe.utils.copy_to_clipboard(kind === "link" ? r.join_url : r.invitation || r.join_url);
		});
	},

	panelist_template() {
		const csv = "Name,Email\nRavi Kumar,ravi.kumar@example.org\nAsha Rao,asha.rao@example.org\n";
		const url = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
		const a = Object.assign(document.createElement("a"), { href: url, download: "panelists_template.csv" });
		document.body.appendChild(a);
		a.click();
		a.remove();
		URL.revokeObjectURL(url);
	},

	import_panelists(frm) {
		const current = (frm.doc.panelists || []).length;
		const d = new frappe.ui.Dialog({
			title: __("Import panelists"),
			fields: [
				{
					fieldname: "paste",
					fieldtype: "Small Text",
					label: __("Paste a list"),
					description: __("One per line: <b>Name, email</b> or just the email. Copying two columns straight from Excel works too."),
				},
				{
					fieldname: "file",
					fieldtype: "Attach",
					label: __("Or upload a CSV / Excel file"),
					description: __("Columns Name and Email (any order). Use <b>Panelists → Download Template</b> for an example."),
				},
				{
					fieldname: "mode",
					fieldtype: "Select",
					label: __("What to do with the {0} panelist(s) already listed", [current]),
					options: [
						{ label: __("Keep them and add the new ones"), value: "add" },
						{ label: __("Replace the list"), value: "replace" },
					],
					default: "add",
					depends_on: current ? "eval:1" : "eval:0",
				},
			],
			primary_action_label: __("Import"),
			primary_action: (values) => {
				if (!values.paste && !values.file) {
					frappe.msgprint(__("Paste a list or upload a file."));
					return;
				}
				frappe.call({
					method: "zoomops.api.parse_panelists",
					args: { text: values.paste || null, file_url: values.file || null },
					freeze: true,
					freeze_message: __("Reading the list…"),
					callback: (r) => {
						const res = r.message || {};
						if (values.mode === "replace") frm.clear_table("panelists");
						const have = new Set((frm.doc.panelists || []).map((p) => (p.email || "").toLowerCase()));
						let added = 0, already = 0;
						(res.panelists || []).forEach((p) => {
							if (have.has(p.email)) {
								already++;
								return;
							}
							frm.add_child("panelists", { panelist_name: p.panelist_name, email: p.email });
							have.add(p.email);
							added++;
						});
						frm.refresh_field("panelists");
						d.hide();
						const esc = frappe.utils.escape_html;
						let msg = `<p>${__("Added {0} panelist(s).", [`<b>${added}</b>`])}`;
						if (already) msg += ` ${__("{0} were already listed.", [already])}`;
						msg += `</p>`;
						if (res.error_count) {
							msg += `<p class="text-danger">${__("{0} row(s) skipped (no valid email):", [res.error_count])}</p><ul>` +
								res.errors.map((e) => `<li>${esc(e)}</li>`).join("") + "</ul>";
						}
						msg += `<p>${__("Check the list, then <b>Save</b>: the panelists are sent to Zoom and each gets a personal join link.")}</p>`;
						frappe.msgprint({ title: __("Panelists imported"), message: msg, indicator: res.error_count ? "orange" : "green" });
					},
				});
			},
		});
		d.show();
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
				}, { freeze: true });
			},
		});
		d.show();
	},

	show_alerts(frm) {
		const doc = frm.doc;
		const esc = frappe.utils.escape_html;
		const label = this.label(frm).toLowerCase();
		if (doc.sync_status === "Failed" && doc.sync_error) {
			frm.dashboard.set_headline_alert(`<div class="text-danger">${__("Zoom rejected the last change")}: ${esc(doc.sync_error)}</div>`);
		} else if (doc.sync_status === "Conflict") {
			frm.dashboard.set_headline_alert(
				`<div class="text-danger">${__("This {0} was changed in both Desk and Zoom. Resolve the conflict to continue syncing.", [label])}</div>`
			);
		} else if (doc.sync_status === "Pending" && !frm.is_new()) {
			frm.dashboard.set_headline_alert(
				`<div class="text-warning">${__("Sending changes to Zoom…")}${doc.sync_error ? " " + esc(doc.sync_error) : ""}</div>`
			);
		} else if (this.is_webinar(frm) && doc.registration_url) {
			frm.dashboard.set_headline_alert(
				`${__("Registration link")}: <a href="${encodeURI(doc.registration_url)}" target="_blank" rel="noopener">${esc(doc.registration_url)}</a>
				 &nbsp;·&nbsp; ${__("Registrants")}: <b>${doc.registrants_total || 0}</b>
				 ${doc.registrants_pending ? `&nbsp;·&nbsp; <span class="text-warning">${__("Awaiting approval")}: <b>${doc.registrants_pending}</b></span>` : ""}`
			);
		} else if (doc.join_url) {
			frm.dashboard.set_headline_alert(
				`${__("Join link")}: <a href="${encodeURI(doc.join_url)}" target="_blank" rel="noopener">${esc(doc.join_url)}</a>`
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
		const web = this.is_webinar(frm);
		this.call(
			"get_availability",
			{
				start_time: frm.doc.start_time,
				duration: frm.doc.duration || 60,
				exclude: frm.is_new() ? "" : frm.doc.name,
				kind: web ? "webinar" : "meeting",
			},
			(rows) => {
				rows = rows || [];
				if (!rows.length) {
					frappe.msgprint(
						web
							? __("No hosts are marked as having a webinar licence. Open Zoom Host and tick <b>Has Webinar Licence</b> for hosts with the Zoom Webinars add-on.")
							: __("No licensed hosts found. Run Test Connection on your Zoom accounts first.")
					);
					return;
				}
				const esc = frappe.utils.escape_html;
				const d = new frappe.ui.Dialog({
					title: web ? __("Free webinar hosts for this time") : __("Free accounts for this time"),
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
