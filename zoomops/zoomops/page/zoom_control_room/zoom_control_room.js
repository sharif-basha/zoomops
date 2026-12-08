frappe.pages["zoom-control-room"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Zoom Control Room"), single_column: true });
	wrapper.zoomops_control = new ZoomControlRoom(page);
};
frappe.pages["zoom-control-room"].on_page_show = function (wrapper) {
	wrapper.zoomops_control && wrapper.zoomops_control.refresh();
};

class ZoomControlRoom {
	constructor(page) {
		this.page = page;
		const f = (opts) => page.add_field({ ...opts, change: () => this.refresh() });
		this.account = f({ fieldname: "zoom_account", label: __("Zoom Account"), fieldtype: "Link", options: "Zoom Account" });
		this.type = f({ fieldname: "event_type", label: __("Type"), fieldtype: "Select", options: ["", "Meeting", "Webinar"] });
		this.host = f({
			fieldname: "host", label: __("Host"), fieldtype: "Link", options: "Zoom Host",
			get_query: () => ({ filters: this.account.get_value() ? { zoom_account: this.account.get_value() } : {} }),
		});
		this.from = f({ fieldname: "from_date", label: __("Period from"), fieldtype: "Date", default: frappe.datetime.add_days(frappe.datetime.get_today(), -6) });
		this.to = f({ fieldname: "to_date", label: __("to"), fieldtype: "Date", default: frappe.datetime.get_today() });
		page.set_primary_action(__("Refresh"), () => this.refresh(), "refresh");
		page.add_inner_button(__("Live Board"), () => frappe.set_route("zoom-live-board"));
		page.add_menu_item(__("Download today's run sheet (CSV)"), () => this.download("today"));
		page.add_menu_item(__("Download participant log (CSV)"), () => this.download("participant_log"));
		this.$body = $(`<div class="zcr"></div>`).appendTo(page.main);
		this.styles();
		this.refresh();
		this.timer = setInterval(() => this.refresh(true), 60000);
	}

	refresh(silent) {
		if (silent && frappe.get_route()[0] !== "zoom-control-room") return;
		frappe.call({
			method: "zoomops.control_room.get_control_room",
			args: {
				zoom_account: this.account.get_value() || null,
				event_type: this.type.get_value() || null,
				host: this.host.get_value() || null,
				from_date: this.from.get_value(),
				to_date: this.to.get_value(),
			},
			freeze: !silent && !this.data,
			callback: (r) => {
				this.data = r.message;
				this.render();
			},
		});
	}

	// ---------------------------------------------------------------- helpers
	esc(v) { return frappe.utils.escape_html(v == null ? "" : String(v)); }
	time(v) { return v ? frappe.datetime.str_to_user(v).split(" ").slice(-1)[0].slice(0, 5) : ""; }
	dt(v) { return v ? frappe.datetime.str_to_user(v).slice(0, 16) : ""; }
	num(v, suffix = "") { return v === null || v === undefined || v === "" ? "" : `${v}${suffix}`; }
	link(doctype, name, label) {
		return name ? `<a href="/app/${frappe.router.slug(doctype)}/${encodeURIComponent(name)}">${this.esc(label || name)}</a>` : this.esc(label);
	}
	pill(status) {
		const c = { Running: "red", Completed: "green", Upcoming: "blue", "Due now": "orange", "Awaiting Zoom report": "gray",
			"Not held": "orange", Cancelled: "darkgrey", Meeting: "blue", Webinar: "purple", Busy: "red", Free: "green" }[status] || "gray";
		return `<span class="indicator-pill ${c}">${this.esc(__(status))}</span>`;
	}
	warn(v, limit, cls) { return v !== null && v !== undefined && v > limit ? `<span class="${cls}">${v}</span>` : this.num(v); }
	low(v) { return v !== null && v !== undefined && v < 50 ? `<span class="zcr-bad">${v}%</span>` : this.num(v, "%"); }

	table(cols, rows, empty) {
		if (!rows.length) return `<div class="zcr-empty">${empty || __("Nothing to show")}</div>`;
		const head = cols.map((c) => `<th class="${c.num ? "text-right" : ""}">${c.label}</th>`).join("");
		const body = rows.map((r) => `<tr>${cols.map((c) => `<td class="${c.num ? "text-right" : ""} ${c.wrap ? "zcr-wrap" : ""}">${c.render(r)}</td>`).join("")}</tr>`).join("");
		return `<div class="zcr-table"><table class="table table-sm"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
	}
	card(title, inner, cls = "") { return `<div class="zcr-card ${cls}"><div class="zcr-card-title">${title}</div>${inner}</div>`; }
	kpi(label, value, sub, cls = "") {
		return `<div class="zcr-kpi ${cls}"><div class="zcr-kpi-value">${value}</div><div class="zcr-kpi-label">${label}</div><div class="zcr-kpi-sub">${sub || ""}</div></div>`;
	}

	// ---------------------------------------------------------------- render
	render() {
		const d = this.data;
		if (!d) return;
		const k = d.kpis;
		const C = (key, label, render, opts = {}) => ({ key, label, render, ...opts });
		const topic = (r) => this.link("Zoom Meeting", r.session, r.topic);

		const html = `
			<div class="zcr-section">${__("Today and right now")} <span class="text-muted">· ${__("updated")} ${this.time(d.now)} · ${__("refreshes every minute")}</span></div>
			<div class="zcr-kpis">
				${this.kpi(__("Planned today"), k.planned_today, __("sessions scheduled"))}
				${this.kpi(__("Running now"), k.running, k.in_meetings_now ? __("{0} people in meetings", [k.in_meetings_now]) : __("meetings + webinars"), k.running ? "zcr-hot" : "")}
				${this.kpi(__("Completed today"), k.completed_today, __("sessions held"))}
				${this.kpi(__("Not held / overdue"), k.missed_today, __("needs follow-up"), k.missed_today ? "zcr-warn" : "")}
				${this.kpi(__("People today"), k.people_today, __("unique participants"))}
				${this.kpi(__("Hours delivered"), k.hours_today, __("today"))}
			</div>
			<div class="zcr-grid zcr-7-5">
				${this.card(__("Running now"), this.table([
					C("a", __("Account"), (r) => this.esc(r.account)), C("t", __("Type"), (r) => this.pill(r.event_type)),
					C("topic", __("Topic"), topic, { wrap: 1 }), C("h", __("Host"), (r) => this.esc(r.host)),
					C("s", __("Started"), (r) => this.time(r.actual_start || r.planned_start)),
					C("run", __("Running for"), (r) => this.num(r.running_min, " min"), { num: 1 }),
					C("p", __("Planned"), (r) => this.num(r.planned_min, " min"), { num: 1 }),
					C("j", "", (r) => (r.join_url ? `<a href="${encodeURI(r.join_url)}" target="_blank">${__("Join")}</a>` : "")),
				], d.running, __("Nothing is running right now.")))}
				${this.card(__("Starting in the next 2 hours"), this.table([
					C("s", __("Starts"), (r) => `<b>${this.time(r.planned_start)}</b>`), C("a", __("Account"), (r) => this.esc(r.account)),
					C("t", __("Type"), (r) => this.pill(r.event_type)), C("topic", __("Topic"), topic, { wrap: 1 }),
					C("h", __("Host"), (r) => this.esc(r.host)), C("p", __("Length"), (r) => this.num(r.planned_min, " min"), { num: 1 }),
				], d.next, __("Nothing starts in the next 2 hours.")))}
			</div>
			${this.card(__("Today's run sheet"), this.table([
				C("s", __("Start"), (r) => this.time(r.activity_at)), C("st", __("Status"), (r) => this.pill(r.status)),
				C("t", __("Type"), (r) => this.pill(r.event_type)), C("topic", __("Topic"), topic, { wrap: 1 }),
				C("a", __("Account"), (r) => this.esc(r.account)), C("h", __("Host"), (r) => this.esc(r.host)),
				C("ps", __("Planned"), (r) => this.time(r.planned_start)), C("as", __("Actual"), (r) => this.time(r.actual_start)),
				C("dl", __("Delay"), (r) => this.warn(r.delay, 10, "zcr-bad"), { num: 1 }),
				C("pm", __("Planned min"), (r) => this.num(r.planned_min), { num: 1 }),
				C("am", __("Actual min"), (r) => this.num(r.actual_min), { num: 1 }),
				C("ov", __("Overrun"), (r) => this.warn(r.overrun, 10, "zcr-amber"), { num: 1 }),
				C("at", __("Attendees"), (r) => this.num(r.attendees), { num: 1 }),
				C("pk", __("Peak"), (r) => this.num(r.peak), { num: 1 }),
				C("ap", __("Attendance"), (r) => this.low(r.attendance), { num: 1 }),
				C("is", __("Needs attention"), (r) => (r.issues ? `<span class="zcr-bad">${this.esc(r.issues)}</span>` : "")),
			], d.today, __("No sessions today.")))}
			<div class="zcr-grid zcr-5-7">
				${this.card(__("Accounts right now"), this.table([
					C("a", __("Account"), (r) => `<span class="zcr-dot" style="background:${this.esc(r.color)}"></span>${this.link("Zoom Account", r.account)}`),
					C("n", __("Now"), (r) => this.pill(r.busy ? "Busy" : "Free")),
					C("t", __("Today"), (r) => this.num(r.today), { num: 1 }),
					C("ns", __("Next"), (r) => (r.next_start ? `${this.dt(r.next_start)}<div class="text-muted small">${this.esc(r.next_topic)}</div>` : "")),
					C("n7", __("Next 7 days"), (r) => this.num(r.next7), { num: 1 }),
					C("p", __("Sync problems"), (r) => (r.problems ? `<span class="zcr-bad">${r.problems}</span>` : "0"), { num: 1 }),
					C("c", __("Connection"), (r) => (r.auth === "Active" ? "" : `<span class="zcr-bad">${this.esc(__(r.auth))}</span>`)),
				], d.accounts))}
				${this.card(__("Needs attention in the period"), this.table([
					C("s", __("When"), (r) => this.dt(r.activity_at)), C("is", __("Issue"), (r) => `<span class="zcr-bad">${this.esc(r.issues)}</span>`),
					C("st", __("Status"), (r) => this.pill(r.status)), C("topic", __("Topic"), topic, { wrap: 1 }),
					C("a", __("Account"), (r) => this.esc(r.account)), C("h", __("Host"), (r) => this.esc(r.host)),
				], d.issues, __("No issues in the selected period.")))}
			</div>

			<div class="zcr-section">${__("Selected period")}: ${frappe.datetime.str_to_user(d.period.from)} – ${frappe.datetime.str_to_user(d.period.to)}
				<span class="text-muted">· ${d.period_totals.sessions} ${__("planned")} · ${d.period_totals.completed} ${__("held")} · ${d.period_totals.not_held} ${__("not held")} · ${d.period_totals.people} ${__("people")} · ${d.period_totals.hours} ${__("hours")}</span></div>
			<div class="zcr-grid zcr-6-6">
				${this.card(__("Sessions per day by outcome"), `<div class="zcr-chart" data-chart="outcome"></div>`)}
				${this.card(__("Hours planned vs delivered"), `<div class="zcr-chart" data-chart="hours"></div>`)}
			</div>
			<div class="zcr-grid zcr-4-3-5">
				${this.card(__("How long people stayed"), `<div class="zcr-chart" data-chart="buckets"></div>`)}
				${this.card(__("Internal vs external"), `<div class="zcr-chart" data-chart="audience"></div>`)}
				${this.card(__("Joining behaviour by session"), this.table([
					C("topic", __("Session"), (r) => this.esc(r.topic), { wrap: 1 }), C("p", __("People"), (r) => r.people, { num: 1 }),
					C("l", __("Joined late"), (r) => r.late, { num: 1 }), C("e", __("Left early"), (r) => r.early, { num: 1 }),
					C("m", __("Avg min"), (r) => this.num(r.avg_minutes), { num: 1 }), C("pc", __("Avg %"), (r) => this.num(r.avg_pct, "%"), { num: 1 }),
				], d.behaviour, __("No participant data in this period.")))}
			</div>
			${this.card(__("Completed sessions: plan vs actual"), this.table([
				C("s", __("Started"), (r) => this.dt(r.actual_start)), C("t", __("Type"), (r) => this.pill(r.event_type)),
				C("topic", __("Topic"), (r) => this.link("Zoom Meeting Instance", r.run, r.topic), { wrap: 1 }),
				C("a", __("Account"), (r) => this.esc(r.account)), C("h", __("Host"), (r) => this.esc(r.host)),
				C("pm", __("Planned min"), (r) => this.num(r.planned_min), { num: 1 }), C("am", __("Actual min"), (r) => this.num(r.actual_min), { num: 1 }),
				C("ov", __("Overrun"), (r) => this.warn(r.overrun, 10, "zcr-amber"), { num: 1 }),
				C("dl", __("Delay"), (r) => this.warn(r.delay, 10, "zcr-bad"), { num: 1 }),
				C("at", __("Attendees"), (r) => this.num(r.attendees), { num: 1 }), C("pk", __("Peak"), (r) => this.num(r.peak), { num: 1 }),
				C("ap", __("Attendance"), (r) => this.low(r.attendance), { num: 1 }),
				C("mn", __("Avg min attended"), (r) => this.num(r.avg_minutes), { num: 1 }),
				C("rg", __("Registrants"), (r) => (r.event_type === "Webinar" ? `${r.registrants_attended || 0} / ${r.registrants || 0}` : ""), { num: 1 }),
			], d.completed, __("No completed sessions in this period.")))}
			<div class="zcr-grid zcr-6-6">
				${this.card(__("Account scorecard"), this.score(d.account_scorecard, __("Account")))}
				${this.card(__("Host scorecard"), this.score(d.host_scorecard, __("Host · Account")))}
			</div>
			${this.card(__("Participant log") + (d.participant_total > d.participant_log.length ? ` <span class="text-muted small">(${__("latest {0} of {1}; download for all", [d.participant_log.length, d.participant_total])})</span>` : ""), this.table([
				C("j", __("Joined"), (r) => this.dt(r.joined)), C("l", __("Left"), (r) => this.time(r.left)),
				C("n", __("Participant"), (r) => this.esc(r.name)), C("e", __("Email"), (r) => this.esc(r.email)),
				C("au", __("Audience"), (r) => this.esc(__(r.audience))), C("t", __("Session"), (r) => this.link("Zoom Meeting Instance", r.run, r.topic), { wrap: 1 }),
				C("a", __("Account"), (r) => this.esc(r.account)), C("m", __("Minutes"), (r) => this.num(r.minutes), { num: 1 }),
				C("p", __("% of session"), (r) => this.num(r.pct, "%"), { num: 1 }),
				C("f", __("Flags"), (r) => [r.late ? __("joined late") : "", r.early ? __("left early") : "", r.in_now ? __("in meeting now") : ""].filter(Boolean).join(", ")),
			], d.participant_log, __("No participants in this period.")))}`;
		this.$body.html(html);
		this.charts();
	}

	score(rows, label) {
		const C = (key, l, render, opts = {}) => ({ key, label: l, render, ...opts });
		return this.table([
			C("k", label, (r) => this.esc(r.key)), C("p", __("Planned"), (r) => r.planned, { num: 1 }),
			C("c", __("Held"), (r) => r.completed, { num: 1 }), C("n", __("Not held"), (r) => r.not_held, { num: 1 }),
			C("hp", __("Held %"), (r) => this.num(r.held_pct, "%"), { num: 1 }),
			C("ot", __("On time %"), (r) => this.num(r.on_time_pct, "%"), { num: 1 }),
			C("ov", __("Avg overrun"), (r) => this.num(r.avg_overrun), { num: 1 }),
			C("at", __("Attendance"), (r) => this.low(r.attendance), { num: 1 }),
			C("h", __("Hours"), (r) => r.hours, { num: 1 }),
		], rows, __("No sessions in this period."));
	}

	charts() {
		const d = this.data;
		const make = (key, opts) => {
			const el = this.$body.find(`[data-chart="${key}"]`)[0];
			if (!el) return;
			const values = opts.data.datasets.flatMap((s) => s.values);
			if (!values.some((v) => v)) {
				$(el).html(`<div class="zcr-empty">${__("No data in this period.")}</div>`);
				return;
			}
			new frappe.Chart(el, { height: 220, ...opts });
		};
		const o = d.outcome_by_day;
		make("outcome", {
			type: "bar", colors: ["#5AC189", "#FCC700", "#A7A7A7"], barOptions: { stacked: 1 },
			data: { labels: o.labels, datasets: [
				{ name: __("Completed"), values: o.series["Completed"] },
				{ name: __("Not held"), values: o.series["Not held"] },
				{ name: __("Cancelled"), values: o.series["Cancelled"] },
			] },
		});
		const h = d.hours_by_day;
		make("hours", {
			type: "line", colors: ["#B0B8C4", "#2D8CFF"], lineOptions: { dotSize: 4 },
			data: { labels: h.labels, datasets: [{ name: __("Planned"), values: h.planned }, { name: __("Delivered"), values: h.delivered }] },
		});
		make("buckets", {
			type: "bar", colors: ["#2D8CFF"],
			data: { labels: d.time_buckets.labels.map((l) => __(l)), datasets: [{ name: __("Attendances"), values: d.time_buckets.values }] },
		});
		const aud = d.audience || {};
		make("audience", {
			type: "donut", colors: ["#2D8CFF", "#FF7F44"],
			data: { labels: [__("Internal"), __("External")], datasets: [{ name: __("People"), values: [aud.Internal || 0, aud.External || 0] }] },
		});
	}

	download(key) {
		const rows = (this.data && this.data[key]) || [];
		if (!rows.length) return frappe.msgprint(__("Nothing to download."));
		const cols = Object.keys(rows[0]);
		const quote = (v) => `"${String(v == null ? "" : v).replace(/"/g, '""')}"`;
		const csv = [cols.join(","), ...rows.map((r) => cols.map((c) => quote(r[c])).join(","))].join("\n");
		const url = URL.createObjectURL(new Blob(["﻿" + csv], { type: "text/csv" }));
		const a = Object.assign(document.createElement("a"), { href: url, download: `zoom_${key}_${frappe.datetime.get_today()}.csv` });
		document.body.appendChild(a);
		a.click();
		a.remove();
		URL.revokeObjectURL(url);
	}

	styles() {
		if (document.getElementById("zcr-css")) return;
		$(`<style id="zcr-css">
			.zcr { padding: 4px 0 32px; }
			.zcr-section { font-weight: 600; font-size: 15px; color: var(--heading-color); margin: 18px 0 10px; }
			.zcr-kpis { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 12px; margin-bottom: 12px; }
			.zcr-kpi { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 8px; padding: 12px 14px; }
			.zcr-kpi-value { font-size: 26px; font-weight: 600; color: var(--heading-color); line-height: 1.2; }
			.zcr-kpi-label { font-size: 13px; color: var(--text-color); }
			.zcr-kpi-sub { font-size: 11px; color: var(--text-muted); }
			.zcr-kpi.zcr-hot .zcr-kpi-value { color: var(--red-500); }
			.zcr-kpi.zcr-warn .zcr-kpi-value { color: var(--orange-500); }
			.zcr-grid { display: grid; gap: 12px; margin-bottom: 12px; }
			.zcr-7-5 { grid-template-columns: 7fr 5fr; } .zcr-5-7 { grid-template-columns: 5fr 7fr; }
			.zcr-6-6 { grid-template-columns: 1fr 1fr; } .zcr-4-3-5 { grid-template-columns: 4fr 3fr 5fr; }
			.zcr-card { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 8px; padding: 12px 14px; margin-bottom: 12px; min-width: 0; }
			.zcr-grid > .zcr-card { margin-bottom: 0; }
			.zcr-card-title { font-weight: 600; margin-bottom: 8px; color: var(--heading-color); }
			.zcr-table { overflow-x: auto; max-height: 460px; overflow-y: auto; }
			.zcr-table table { margin: 0; font-size: 12px; }
			.zcr-table th { position: sticky; top: 0; background: var(--card-bg); white-space: nowrap; color: var(--text-muted); font-weight: 500; }
			.zcr-table td { white-space: nowrap; vertical-align: top; }
			.zcr-table td.zcr-wrap { white-space: normal; min-width: 180px; }
			.zcr-bad { color: var(--red-500); font-weight: 600; } .zcr-amber { color: var(--orange-600); font-weight: 600; }
			.zcr-empty { color: var(--text-muted); padding: 16px 4px; }
			.zcr-dot { display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 6px; }
			@media (max-width: 1100px) { .zcr-kpis { grid-template-columns: repeat(3, 1fr); } .zcr-7-5, .zcr-5-7, .zcr-6-6, .zcr-4-3-5 { grid-template-columns: 1fr; } }
		</style>`).appendTo(document.head);
	}
}
