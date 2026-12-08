frappe.pages["zoom-live-board"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Zoom Live Board"),
		single_column: true,
	});
	wrapper.zoomops_board = new ZoomLiveBoard(page);
};

frappe.pages["zoom-live-board"].on_page_show = function (wrapper) {
	wrapper.zoomops_board && wrapper.zoomops_board.refresh();
};

class ZoomLiveBoard {
	constructor(page) {
		this.page = page;
		this.data = null;
		this.fetched_at = 0;
		this.date_field = page.add_field({
			fieldname: "date",
			label: __("Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			change: () => this.refresh(),
		});
		page.set_primary_action(__("Refresh"), () => this.refresh(), "refresh");
		page.add_inner_button(__("Calendar"), () => frappe.set_route("List", "Zoom Meeting", "Calendar"));
		page.add_inner_button(__("New Meeting"), () => frappe.new_doc("Zoom Meeting"));

		this.$body = $(`<div class="zoomops-board"></div>`).appendTo(page.main);
		this.add_styles();
		this.refresh();
		this.poll = setInterval(() => this.refresh(true), 30000);
		this.tick = setInterval(() => this.update_clocks(), 1000);
	}

	refresh(silent) {
		if (silent && frappe.get_route()[0] !== "zoom-live-board") return; // page not open
		frappe.call({
			method: "zoomops.live_board.get_live_board",
			args: { date: this.date_field.get_value() || frappe.datetime.get_today() },
			freeze: !silent && !this.data,
			callback: (r) => {
				this.data = r.message;
				this.fetched_at = Date.now();
				this.render();
			},
		});
	}

	// minutes since midnight "now", advanced by the browser clock between refreshes
	now_min() {
		return this.data.now_min + (Date.now() - this.fetched_at) / 60000;
	}

	render() {
		const d = this.data;
		const esc = frappe.utils.escape_html;
		if (!d.accounts.length) {
			this.$body.html(`<div class="zl-empty">${__("No enabled Zoom accounts you can see.")}</div>`);
			return;
		}
		const t = d.totals;
		const range = this.time_range();
		const hours = [];
		for (let h = Math.ceil(range[0] / 60); h * 60 <= range[1]; h++) hours.push(h);
		const pct = (m) => ((Math.min(Math.max(m, range[0]), range[1]) - range[0]) / (range[1] - range[0])) * 100;
		this.pct = pct;

		const kpis = `
			<div class="zl-kpis">
				${this.kpi(__("Live now"), t.live, t.live ? "zl-red" : "")}
				${this.kpi(__("In meetings now"), t.participants_now)}
				${this.kpi(__("Accounts busy"), `${t.accounts_busy} / ${t.accounts}`)}
				${this.kpi(d.is_today ? __("Scheduled today") : __("Scheduled"), t.scheduled)}
				${this.kpi(__("Still to come"), t.remaining)}
			</div>`;

		const axis = `
			<div class="zl-row zl-axis">
				<div class="zl-label"></div>
				<div class="zl-track">
					${hours.map((h) => `<span class="zl-hour" style="left:${pct(h * 60)}%">${this.hour_label(h)}</span>`).join("")}
				</div>
				<div class="zl-side"></div>
			</div>`;

		const rows = d.accounts.map((a) => {
			const bars = a.events.map((e) => {
				const left = pct(e.start_min);
				const width = Math.max(pct(e.end_min) - left, 0.8);
				const title = `${e.topic || ""}\n${this.time(e.start)}${e.end ? " – " + this.time(e.end) : ""} · ${e.host || ""}\n${__(e.state)}`;
				return `<a class="zl-bar zl-${e.state.replace(/\s/g, "-").toLowerCase()}" style="left:${left}%;width:${width}%;--acc:${a.color}"
					href="/app/${frappe.router.slug(e.doctype)}/${encodeURIComponent(e.name)}" title="${esc(title)}">
					<span>${esc(e.topic || "")}</span></a>`;
			}).join("");

			const status = a.live.length
				? a.live.map((e) => `
					<div class="zl-live">
						<span class="zl-dot"></span><b>${__("LIVE")}</b>
						<span class="zl-elapsed" data-since="${e.live_since_min}"></span>
						${e.participants_now === null || e.participants_now === undefined ? "" : `· ${e.participants_now} ${__("in meeting")}`}
						<div class="zl-topic">${esc(e.topic || "")}</div>
					</div>`).join("")
				: a.next
				? `<div class="zl-next">${__("Next")}: <b>${this.time(a.next.start)}</b>
						${d.is_today ? `<span class="zl-countdown" data-at="${a.next.start_min}"></span>` : ""}
						<div class="zl-topic">${esc(a.next.topic || "")}</div></div>`
				: `<div class="zl-free">${a.count ? __("Done for the day") : __("Free all day")}</div>`;

			const warn = a.auth_status !== "Active"
				? `<span class="indicator-pill red" title="${esc(__("Open the account and click Test Connection"))}">${esc(__(a.auth_status))}</span>` : "";

			return `
				<div class="zl-row">
					<div class="zl-label">
						<span class="zl-swatch" style="background:${a.color}"></span>
						<a href="/app/zoom-account/${encodeURIComponent(a.name)}"><b>${esc(a.name)}</b></a> ${warn}
						<div class="zl-sub">${a.count} ${__("today")} · ${a.done} ${__("done")}</div>
					</div>
					<div class="zl-track">
						${hours.map((h) => `<span class="zl-grid" style="left:${pct(h * 60)}%"></span>`).join("")}
						${bars}
						${d.is_today ? `<span class="zl-now" style="left:${pct(this.now_min())}%"></span>` : ""}
					</div>
					<div class="zl-side">${status}</div>
				</div>`;
		}).join("");

		const legend = `
			<div class="zl-legend">
				<span class="zl-key zl-live-key"></span>${__("Live")}
				<span class="zl-key zl-upcoming-key"></span>${__("Upcoming")}
				<span class="zl-key zl-ended-key"></span>${__("Ended")}
				<span class="zl-key zl-due-key"></span>${__("Due now, not started in Zoom")}
				<span class="text-muted">· ${__("Updated")} ${this.time(d.now)} · ${__("refreshes every 30 s")}</span>
			</div>`;

		this.$body.html(kpis + `<div class="zl-board">${axis}${rows}</div>` + legend);
		this.update_clocks();
	}

	update_clocks() {
		if (!this.data || !this.data.is_today) return;
		const now = this.now_min();
		this.$body.find(".zl-elapsed").each(function () {
			const mins = Math.max(0, now - parseFloat($(this).data("since")));
			const h = Math.floor(mins / 60), m = Math.floor(mins % 60), s = Math.floor((mins * 60) % 60);
			$(this).text(`${h ? h + ":" : ""}${String(m).padStart(h ? 2 : 1, "0")}:${String(s).padStart(2, "0")}`);
		});
		this.$body.find(".zl-countdown").each(function () {
			const mins = parseFloat($(this).data("at")) - now;
			if (mins <= 0) return $(this).text(__("starting"));
			const h = Math.floor(mins / 60), m = Math.ceil(mins % 60);
			$(this).text(`(${__("in")} ${h ? h + "h " : ""}${m}m)`);
		});
		if (this.pct) this.$body.find(".zl-now").css("left", this.pct(now) + "%");
	}

	time_range() {
		let lo = 8 * 60, hi = 20 * 60;
		this.data.accounts.forEach((a) =>
			a.events.forEach((e) => {
				lo = Math.min(lo, Math.floor(e.start_min / 60) * 60);
				hi = Math.max(hi, Math.ceil(e.end_min / 60) * 60);
			})
		);
		if (this.data.is_today) {
			lo = Math.min(lo, Math.floor(this.data.now_min / 60) * 60);
			hi = Math.max(hi, Math.ceil(this.data.now_min / 60) * 60 + 60);
		}
		return [Math.max(lo, 0), Math.min(hi, 24 * 60)];
	}

	kpi(label, value, cls = "") {
		return `<div class="zl-kpi ${cls}"><div class="zl-kpi-value">${value}</div><div class="zl-kpi-label">${label}</div></div>`;
	}

	time(str) {
		return str ? frappe.datetime.str_to_user(str).split(" ").slice(-1)[0].slice(0, 5) : "";
	}

	hour_label(h) {
		return `${String(h % 24).padStart(2, "0")}:00`;
	}

	add_styles() {
		if (document.getElementById("zoomops-board-css")) return;
		$(`<style id="zoomops-board-css">
			.zoomops-board { padding: 8px 0 24px; }
			.zl-kpis { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 12px; margin-bottom: 16px; }
			.zl-kpi { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 8px; padding: 12px 16px; }
			.zl-kpi-value { font-size: 24px; font-weight: 600; color: var(--heading-color); }
			.zl-kpi-label { color: var(--text-muted); font-size: 12px; }
			.zl-kpi.zl-red .zl-kpi-value { color: var(--red-500); }
			.zl-board { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 8px; padding: 8px 16px; }
			.zl-row { display: grid; grid-template-columns: 180px 1fr 240px; gap: 16px; align-items: center; padding: 10px 0; border-bottom: 1px solid var(--border-color); }
			.zl-row:last-child { border-bottom: none; }
			.zl-axis { padding: 4px 0; }
			.zl-label a { color: var(--text-color); }
			.zl-sub { color: var(--text-muted); font-size: 12px; margin-left: 18px; }
			.zl-swatch { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 6px; }
			.zl-track { position: relative; height: 34px; }
			.zl-axis .zl-track { height: 16px; }
			.zl-hour { position: absolute; transform: translateX(-50%); font-size: 11px; color: var(--text-muted); }
			.zl-grid { position: absolute; top: 0; bottom: 0; border-left: 1px dashed var(--border-color); }
			.zl-bar { position: absolute; top: 4px; height: 26px; border-radius: 6px; overflow: hidden; white-space: nowrap;
				font-size: 11px; line-height: 26px; padding: 0 6px; text-decoration: none !important;
				background: color-mix(in srgb, var(--acc) 22%, transparent); border: 1px solid var(--acc); color: var(--text-color); }
			.zl-bar span { overflow: hidden; text-overflow: ellipsis; display: block; }
			.zl-bar.zl-live { background: var(--red-500); border-color: var(--red-600); color: #fff; font-weight: 600; }
			.zl-bar.zl-ended { background: var(--gray-200); border-color: var(--gray-400); color: var(--text-muted); }
			.zl-bar.zl-due-now, .zl-bar.zl-not-started { background: transparent; border: 1px dashed var(--orange-500); color: var(--orange-600); }
			.zl-now { position: absolute; top: -4px; bottom: -4px; border-left: 2px solid var(--red-500); }
			.zl-now::before { content: ""; position: absolute; top: -3px; left: -5px; width: 8px; height: 8px; border-radius: 50%; background: var(--red-500); }
			.zl-side { font-size: 12px; }
			.zl-topic { color: var(--text-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 240px; }
			.zl-live b { color: var(--red-500); }
			.zl-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: var(--red-500); margin-right: 4px; animation: zl-pulse 1.4s infinite; }
			@keyframes zl-pulse { 0%, 100% { opacity: 1 } 50% { opacity: .3 } }
			.zl-elapsed { font-variant-numeric: tabular-nums; font-weight: 600; }
			.zl-free { color: var(--text-muted); }
			.zl-legend { margin-top: 10px; font-size: 12px; color: var(--text-muted); display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
			.zl-key { display: inline-block; width: 18px; height: 10px; border-radius: 3px; margin-left: 10px; }
			.zl-live-key { background: var(--red-500); }
			.zl-upcoming-key { background: color-mix(in srgb, var(--blue-500) 22%, transparent); border: 1px solid var(--blue-500); }
			.zl-ended-key { background: var(--gray-200); border: 1px solid var(--gray-400); }
			.zl-due-key { border: 1px dashed var(--orange-500); }
			.zl-empty { padding: 40px; text-align: center; color: var(--text-muted); }
			@media (max-width: 900px) {
				.zl-kpis { grid-template-columns: repeat(2, 1fr); }
				.zl-row { grid-template-columns: 1fr; gap: 6px; }
				.zl-axis { display: none; }
			}
		</style>`).appendTo(document.head);
	}
}
