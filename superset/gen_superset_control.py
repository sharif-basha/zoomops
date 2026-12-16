"""Zoom Control Room: an operations dashboard for the person who runs the Zoom accounts.

Answers: what is running now, what starts next, how today is going against plan,
which sessions need attention, and who attended for how long.

Needs these clickhouse_sync views: v_online_meeting, v_meeting_instance,
v_meeting_participant_session, v_meeting_host.

Run:  python3 gen_superset_control.py OUTPUT_DIR [SQLALCHEMY_URI] [ZIP_NAME]
Env:  ZOOMOPS_DB_UUID / ZOOMOPS_DB_NAME / ZOOMOPS_SCHEMA bind to an existing Superset connection;
      ZOOMOPS_TZ sets the business time zone (default Asia/Kolkata).
"""
import json
import os
import re
import sys
import uuid
import zipfile

import yaml

OUT = sys.argv[1]
URI = sys.argv[2] if len(sys.argv) > 2 else "clickhousedb://default:XXXXXXXXXX@clickhouse-host:8123/erp_warehouse"
ZIP_NAME = sys.argv[3] if len(sys.argv) > 3 else "zoom_control_room_superset.zip"
ROOT = "zoom_control_room"
NS = uuid.UUID("c0a1e2f3-4b5c-4d6e-8f70-112233445566")
TZ = os.environ.get("ZOOMOPS_TZ", "Asia/Kolkata")


def uid(name):
    return str(uuid.uuid5(NS, name))


LEGACY_VIEWS = os.environ.get("ZOOMOPS_LEGACY_VIEWS") == "1"  # 1 = views still named v_zoom_* (pre-2.0)
_VIEW_RENAMES = [  # 2.0 view name -> pre-2.0 view name
    ("v_meeting_instance", "v_zoom_meeting_instance"),
    ("v_meeting_participant_session", "v_zoom_participant_session"),
    ("v_meeting_account_admin", "v_zoom_account_admin"),
    ("v_webinar_registrant", "v_zoom_webinar_registrant"),
    ("v_webinar_panelist", "v_zoom_webinar_panelist"),
    ("v_meeting_webhook_event", "v_zoom_webhook_event"),
    ("v_meeting_sync_conflict", "v_zoom_sync_conflict"),
    ("v_meeting_usage_daily", "v_zoom_usage_daily"),
    ("v_meeting_audit_trail", "v_zoom_audit_trail"),
    ("v_meeting_recording", "v_zoom_recording"),
    ("v_meeting_api_log", "v_zoom_api_log"),
    ("v_meeting_account", "v_zoom_account"),
    ("v_online_meeting", "v_zoom_meeting"),
    ("v_meeting_host", "v_zoom_host"),
]


def _views(text):
    if not LEGACY_VIEWS or not isinstance(text, str):
        return text
    for new, old in _VIEW_RENAMES:
        text = re.sub(rf"\b{new}\b", old, text)
    return text
DB_UUID = os.environ.get("ZOOMOPS_DB_UUID") or str(uuid.uuid5(uuid.UUID("5b0e1f8e-6d1c-4a52-9a0c-2c7b4d3f2a10"), "database"))
DB_NAME = os.environ.get("ZOOMOPS_DB_NAME") or "ZoomOps ClickHouse"
SCHEMA = os.environ.get("ZOOMOPS_SCHEMA") or None
DB_FILE = "".join(ch if ch.isalnum() else "_" for ch in DB_NAME).strip("_")
TS = "2026-12-08T08:00:00.000000+00:00"

files = {}


def put(path, data):
    files[f"{ROOT}/{path}"] = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1000)


put("metadata.yaml", {"version": "1.0.0", "type": "Dashboard", "timestamp": TS})
put(f"databases/{DB_FILE}.yaml", {
    "database_name": DB_NAME, "sqlalchemy_uri": URI, "cache_timeout": None, "expose_in_sqllab": True,
    "allow_run_async": False, "allow_ctas": False, "allow_cvas": False,
    "allow_dml": os.environ.get("ZOOMOPS_ALLOW_DML", "0") == "1",
    "extra": {"allows_virtual_table_explore": True, "metadata_params": {}, "engine_params": {}},
    "uuid": DB_UUID, "version": "1.0.0",
})


# ---------------------------------------------------------------- dataset helpers
def col(name, typ, label=None, dttm=False):
    return {"column_name": name, "verbose_name": label, "is_dttm": dttm, "is_active": True, "type": typ,
            "groupby": True, "filterable": True, "expression": None, "description": None,
            "python_date_format": None, "extra": {}}


def metric(name, expr, label, fmt=None, desc=None):
    return {"metric_name": name, "verbose_name": label, "metric_type": None, "expression": expr,
            "description": desc, "d3format": fmt, "extra": {}, "warning_text": None}


DATASETS = {}


def dataset(key, sql, columns, metrics, main_dttm=None, desc=None):
    d_uuid = uid("dataset:" + key)
    DATASETS[key] = {"uuid": d_uuid, "id": len(DATASETS) + 1}
    put(f"datasets/{DB_FILE}/{key}.yaml", {
        "table_name": key, "main_dttm_col": main_dttm, "description": desc, "default_endpoint": None,
        "offset": 0, "cache_timeout": None, "schema": SCHEMA, "sql": sql.strip() + "\n", "params": None,
        "template_params": None, "filter_select_enabled": True, "fetch_values_predicate": None, "extra": None,
        "uuid": d_uuid, "metrics": metrics, "columns": columns, "version": "1.0.0", "database_uuid": DB_UUID,
    })


DT = f"Nullable(DateTime64(6, '{TZ}'))"
NOW = f"now('{TZ}')"
TODAY = f"toDate(now('{TZ}'))"
ALIVE = "('Deleted', 'Deleted Remotely')"


def dtc(expr):
    """Normalise any DateTime column to one Nullable(DateTime64(6, TZ)) type so UNION ALL lines up."""
    return f"CAST(toTimeZone({expr}, '{TZ}') AS {DT})"


# ---------------------------------------------------------------- D1: run sheet (one row per run or planned session)
RUN_SHEET_SQL = f"""
SELECT
    s.*,
    toDate(s.activity_at) AS activity_day,
    toUInt8(toDate(s.activity_at) = {TODAY}) AS is_today,
    if(s.status = 'Running', toFloat64(dateDiff('minute', coalesce(s.actual_start, s.scheduled_start), {NOW})), NULL) AS running_min,
    arrayStringConcat(arrayFilter(x -> x != '', [
        if(s.status = 'Not held', 'Not held', ''),
        if(s.status = 'Due now', 'Should be running', ''),
        if(s.start_delay_min > 10, 'Late start', ''),
        if(s.overrun_min > 10, 'Overran', ''),
        if(s.status = 'Completed' AND ifNull(s.attendees, 0) = 0, 'No attendees', ''),
        if(s.status = 'Completed' AND s.attendees > 0 AND s.avg_attendance_pct < 50, 'Low attendance', ''),
        if(s.sync_status IN ('Failed', 'Conflict'), 'Sync problem', '')
    ]), ', ') AS issues
FROM (
    SELECT
        CAST(r.zoom_meeting AS Nullable(String)) AS session,
        CAST(r.name AS Nullable(String)) AS run_id,
        CAST(coalesce(r.event_type, 'Meeting') AS Nullable(String)) AS event_type,
        CAST(r.zoom_account AS Nullable(String)) AS zoom_account,
        CAST(coalesce(h.display_name, h.email, r.host) AS Nullable(String)) AS host_name,
        CAST(coalesce(r.topic, m.topic) AS Nullable(String)) AS topic,
        {dtc("if(toDate(m.start_time) = toDate(r.actual_start), m.start_time, NULL)")} AS scheduled_start,
        {dtc("if(toDate(m.start_time) = toDate(r.actual_start), m.end_time, NULL)")} AS scheduled_end,
        CAST(m.duration AS Nullable(Float64)) AS scheduled_min,
        {dtc("r.actual_start")} AS actual_start,
        {dtc("r.actual_end")} AS actual_end,
        CAST(if(r.status = 'Live', toFloat64(dateDiff('minute', r.actual_start, {NOW})), toFloat64(r.duration_min)) AS Nullable(Float64)) AS actual_min,
        CAST(r.start_delay_minutes AS Nullable(Float64)) AS start_delay_min,
        CAST(if(m.duration > 0 AND r.status != 'Live', greatest(toFloat64(r.duration_min) - toFloat64(m.duration), toFloat64(0)), NULL) AS Nullable(Float64)) AS overrun_min,
        CAST(if(r.status = 'Live', 'Running', 'Completed') AS Nullable(String)) AS status,
        CAST(r.unique_participants AS Nullable(Float64)) AS attendees,
        CAST(r.peak_concurrency AS Nullable(Float64)) AS peak,
        CAST(r.avg_attendance_percent AS Nullable(Float64)) AS avg_attendance_pct,
        CAST(r.avg_attendance_minutes AS Nullable(Float64)) AS avg_minutes_attended,
        CAST(r.late_joiners AS Nullable(Float64)) AS late_joiners,
        CAST(r.registrants_approved AS Nullable(Float64)) AS registrants,
        CAST(r.registrants_attended AS Nullable(Float64)) AS registrants_attended,
        CAST(m.sync_status AS Nullable(String)) AS sync_status,
        CAST(m.join_url AS Nullable(String)) AS join_url,
        {dtc("r.actual_start")} AS activity_at
    FROM v_meeting_instance AS r
    LEFT JOIN v_online_meeting AS m ON m.name = r.zoom_meeting
    LEFT JOIN v_meeting_host AS h ON h.name = r.host
    WHERE r.actual_start IS NOT NULL

    UNION ALL

    SELECT
        CAST(m.name AS Nullable(String)) AS session,
        CAST(NULL AS Nullable(String)) AS run_id,
        CAST(coalesce(m.event_type, 'Meeting') AS Nullable(String)) AS event_type,
        CAST(m.zoom_account AS Nullable(String)) AS zoom_account,
        CAST(coalesce(h.display_name, h.email, m.host) AS Nullable(String)) AS host_name,
        CAST(m.topic AS Nullable(String)) AS topic,
        {dtc("m.start_time")} AS scheduled_start,
        {dtc("m.end_time")} AS scheduled_end,
        CAST(m.duration AS Nullable(Float64)) AS scheduled_min,
        CAST(NULL AS {DT}) AS actual_start,
        CAST(NULL AS {DT}) AS actual_end,
        CAST(if(m.zoom_status = 'started', toFloat64(dateDiff('minute', m.start_time, {NOW})), NULL) AS Nullable(Float64)) AS actual_min,
        CAST(NULL AS Nullable(Float64)) AS start_delay_min,
        CAST(NULL AS Nullable(Float64)) AS overrun_min,
        CAST(multiIf(
            m.sync_status IN {ALIVE}, 'Cancelled',
            m.zoom_status = 'started', 'Running',
            m.start_time > {NOW}, 'Upcoming',
            m.end_time > {NOW}, 'Due now',
            dateDiff('hour', m.end_time, {NOW}) < 24, 'Awaiting Zoom report',
            'Not held') AS Nullable(String)) AS status,
        CAST(NULL AS Nullable(Float64)) AS attendees,
        CAST(NULL AS Nullable(Float64)) AS peak,
        CAST(NULL AS Nullable(Float64)) AS avg_attendance_pct,
        CAST(NULL AS Nullable(Float64)) AS avg_minutes_attended,
        CAST(NULL AS Nullable(Float64)) AS late_joiners,
        CAST(m.registrants_total AS Nullable(Float64)) AS registrants,
        CAST(NULL AS Nullable(Float64)) AS registrants_attended,
        CAST(m.sync_status AS Nullable(String)) AS sync_status,
        CAST(m.join_url AS Nullable(String)) AS join_url,
        {dtc("m.start_time")} AS activity_at
    FROM v_online_meeting AS m
    LEFT JOIN (
        SELECT zoom_meeting, toDate(actual_start) AS d, count() AS n
        FROM v_meeting_instance
        WHERE actual_start IS NOT NULL
        GROUP BY zoom_meeting, d
    ) AS x ON x.zoom_meeting = m.name AND x.d = toDate(m.start_time)
    LEFT JOIN v_meeting_host AS h ON h.name = m.host
    WHERE m.start_time IS NOT NULL AND x.n = 0 AND ifNull(m.sync_status, '') != 'Completed'
) AS s
"""

dataset(
    "zoom_control_run_sheet",
    RUN_SHEET_SQL,
    [
        col("session", "String", "Meeting / Webinar"), col("run_id", "String", "Run"), col("event_type", "String", "Type"),
        col("zoom_account", "String", "Account"), col("host_name", "String", "Host"), col("topic", "String", "Topic"),
        col("scheduled_start", "DateTime64(6)", "Planned start", True), col("scheduled_end", "DateTime64(6)", "Planned end", True),
        col("scheduled_min", "Float64", "Planned min"), col("actual_start", "DateTime64(6)", "Actual start", True),
        col("actual_end", "DateTime64(6)", "Actual end", True), col("actual_min", "Float64", "Actual min"),
        col("start_delay_min", "Float64", "Start delay (min)"), col("overrun_min", "Float64", "Overrun (min)"),
        col("status", "String", "Status"), col("attendees", "Float64", "Attendees"), col("peak", "Float64", "Peak"),
        col("avg_attendance_pct", "Float64", "Avg attendance %"), col("avg_minutes_attended", "Float64", "Avg min attended"),
        col("late_joiners", "Float64", "Late joiners"), col("registrants", "Float64", "Registrants"),
        col("registrants_attended", "Float64", "Registrants attended"), col("sync_status", "String", "Sync status"),
        col("join_url", "String", "Join link"), col("activity_at", "DateTime64(6)", "Start", True),
        col("activity_day", "Date", "Day", True), col("is_today", "UInt8", "Is today"),
        col("running_min", "Float64", "Running for (min)"), col("issues", "String", "Needs attention"),
    ],
    [
        metric("sessions", "count()", "Sessions", ",d"),
        metric("planned", "countIf(status != 'Cancelled')", "Planned", ",d"),
        metric("completed", "countIf(status = 'Completed')", "Completed", ",d"),
        metric("running", "countIf(status = 'Running')", "Running now", ",d"),
        metric("not_held", "countIf(status IN ('Not held', 'Due now'))", "Not held / overdue", ",d"),
        metric("awaiting", "countIf(status = 'Awaiting Zoom report')", "Awaiting Zoom report", ",d"),
        metric("upcoming", "countIf(status = 'Upcoming')", "Upcoming", ",d"),
        metric("cancelled", "countIf(status = 'Cancelled')", "Cancelled", ",d"),
        metric("hours_delivered", "round(sumIf(ifNull(actual_min, 0), status IN ('Completed', 'Running')) / 60, 1)", "Hours delivered", ",.1f"),
        metric("hours_planned", "round(sumIf(ifNull(scheduled_min, 0), status != 'Cancelled') / 60, 1)", "Hours planned", ",.1f"),
        metric("attendees_sum", "sum(ifNull(attendees, 0))", "Attendees", ",d"),
        metric("avg_attendees", "round(avgIf(attendees, status = 'Completed'), 1)", "Avg attendees", ",.1f"),
        metric("avg_attendance", "round(avg(avg_attendance_pct), 1)", "Avg attendance %", ".1f"),
        metric("avg_delay", "round(avg(start_delay_min), 1)", "Avg start delay (min)", ".1f"),
        metric("avg_overrun", "round(avg(overrun_min), 1)", "Avg overrun (min)", ".1f"),
        metric("on_time_pct", "round(100 * countIf(start_delay_min <= 5) / nullIf(countIf(start_delay_min IS NOT NULL), 0), 1)",
               "Started on time %", ".1f", "Share of runs that started at most 5 minutes late"),
        metric("completion_pct", "round(100 * countIf(status = 'Completed') / nullIf(countIf(status IN ('Completed', 'Not held')), 0), 1)",
               "Held as planned %", ".1f", "Completed / (completed + not held)"),
        metric("issues_count", "countIf(issues != '')", "Sessions needing attention", ",d"),
    ],
    main_dttm="activity_at",
    desc="Control run sheet: one row per session that ran, plus planned sessions that have not run (yet).",
)

# ---------------------------------------------------------------- D2: participants
dataset(
    "zoom_control_participants",
    f"""
SELECT
    p.*,
    round(100 * p.minutes / nullIf(p.session_minutes, 0), 1) AS pct_of_session,
    multiIf(p.minutes < 5, '1. under 5 min', p.minutes < 15, '2. 5-15 min', p.minutes < 30, '3. 15-30 min',
            p.minutes < 60, '4. 30-60 min', '5. 60+ min') AS time_bucket,
    toUInt8(toDate(p.joined_at) = {TODAY}) AS is_today
FROM (
    SELECT
        toString(s.name) AS row_id,
        i.zoom_account AS zoom_account,
        coalesce(i.event_type, 'Meeting') AS event_type,
        coalesce(h.display_name, h.email, i.host) AS host_name,
        i.topic AS topic,
        i.name AS run_id,
        coalesce(nullIf(s.display_name, ''), s.user_email, 'Unknown') AS participant,
        lower(s.user_email) AS email,
        coalesce(nullIf(lower(s.user_email), ''), lower(s.display_name)) AS person_key,
        if(s.internal_user = 1, 'Internal', 'External') AS audience,
        toTimeZone(s.join_time, '{TZ}') AS joined_at,
        toTimeZone(s.leave_time, '{TZ}') AS left_at,
        round(if(s.leave_time IS NULL, toFloat64(dateDiff('second', s.join_time, {NOW})), toFloat64(ifNull(s.duration_sec, 0))) / 60, 1) AS minutes,
        if(i.status = 'Live', toFloat64(dateDiff('minute', i.actual_start, {NOW})), toFloat64(i.duration_min)) AS session_minutes,
        toUInt8(dateDiff('minute', i.actual_start, s.join_time) > 5) AS late_join,
        toUInt8(i.actual_end IS NOT NULL AND s.leave_time IS NOT NULL AND dateDiff('minute', s.leave_time, i.actual_end) > 5) AS left_early,
        toUInt8(s.leave_time IS NULL AND i.status = 'Live') AS in_meeting_now
    FROM v_meeting_participant_session AS s
    INNER JOIN v_meeting_instance AS i ON i.name = s.meeting_instance
    LEFT JOIN v_meeting_host AS h ON h.name = i.host
) AS p
""",
    [
        col("row_id", "String", "Row"), col("zoom_account", "String", "Account"), col("event_type", "String", "Type"),
        col("host_name", "String", "Host"), col("topic", "String", "Session"), col("run_id", "String", "Run"),
        col("participant", "String", "Participant"), col("email", "String", "Email"), col("person_key", "String", "Person"),
        col("audience", "String", "Internal / External"), col("joined_at", "DateTime64(6)", "Joined", True),
        col("left_at", "DateTime64(6)", "Left", True), col("minutes", "Float64", "Minutes"),
        col("session_minutes", "Float64", "Session length (min)"), col("late_join", "UInt8", "Joined late"),
        col("left_early", "UInt8", "Left early"), col("in_meeting_now", "UInt8", "In meeting now"),
        col("pct_of_session", "Float64", "% of session"), col("time_bucket", "String", "Time in session"),
        col("is_today", "UInt8", "Is today"),
    ],
    [
        metric("attendances", "count()", "Attendances", ",d"),
        metric("people", "uniqExact(person_key)", "People", ",d"),
        metric("hours_attended", "round(sum(minutes) / 60, 1)", "Hours attended", ",.1f"),
        metric("avg_minutes", "round(avg(minutes), 1)", "Avg minutes", ",.1f"),
        metric("avg_pct", "round(avg(pct_of_session), 1)", "Avg % of session", ".1f"),
        metric("late_joins", "sum(late_join)", "Joined late", ",d"),
        metric("early_leaves", "sum(left_early)", "Left early", ",d"),
        metric("in_now", "sum(in_meeting_now)", "In meetings now", ",d"),
        metric("sessions_attended", "uniqExact(run_id)", "Sessions", ",d"),
    ],
    main_dttm="joined_at",
    desc="Every join/leave of every participant, with time in session and joining behaviour.",
)

# ---------------------------------------------------------------- D3: accounts right now
dataset(
    "zoom_control_accounts",
    f"""
SELECT
    m.zoom_account AS zoom_account,
    countIf(toDate(m.start_time) = {TODAY} AND m.sync_status NOT IN {ALIVE}) AS sessions_today,
    countIf(m.sync_status NOT IN {ALIVE} AND (m.zoom_status = 'started' OR (m.start_time <= {NOW} AND m.end_time > {NOW}))) AS busy_now,
    minIf(m.start_time, m.start_time > {NOW} AND m.sync_status NOT IN {ALIVE}) AS next_start,
    argMinIf(m.topic, m.start_time, m.start_time > {NOW} AND m.sync_status NOT IN {ALIVE}) AS next_topic,
    countIf(m.start_time > {NOW} AND m.start_time < {NOW} + INTERVAL 7 DAY AND m.sync_status NOT IN {ALIVE}) AS next_7_days,
    countIf(m.sync_status IN ('Failed', 'Conflict')) AS sync_problems,
    countIf(m.sync_status = 'Pending') AS pending_changes,
    if(busy_now > 0, 'Busy', 'Free') AS state
FROM v_online_meeting AS m
GROUP BY m.zoom_account
""",
    [
        col("zoom_account", "String", "Account"), col("sessions_today", "UInt64", "Sessions today"),
        col("busy_now", "UInt64", "Running now"), col("next_start", "DateTime64(6)", "Next session", True),
        col("next_topic", "String", "Next topic"), col("next_7_days", "UInt64", "Next 7 days"),
        col("sync_problems", "UInt64", "Sync problems"), col("pending_changes", "UInt64", "Pending changes"),
        col("state", "String", "Now"),
    ],
    [metric("accounts", "count()", "Accounts", ",d"), metric("accounts_busy", "countIf(busy_now > 0)", "Accounts busy", ",d")],
    main_dttm=None,
    desc="One row per Zoom account: busy or free now, today's load, next session.",
)

# ---------------------------------------------------------------- charts
CHARTS = []
RS, PT, AC = "zoom_control_run_sheet", "zoom_control_participants", "zoom_control_accounts"


def sqlf(expr):
    return {"clause": "WHERE", "expressionType": "SQL", "sqlExpression": expr}


def tr(column):
    return {"clause": "WHERE", "comparator": "No filter", "expressionType": "SIMPLE", "operator": "TEMPORAL_RANGE", "subject": column}


def chart(key, name, viz, ds, params, desc=None):
    cid = len(CHARTS) + 1
    c_uuid = uid("chart:" + key)
    p = {"datasource": f"{DATASETS[ds]['id']}__table", "viz_type": viz, "color_scheme": "supersetColors", "extra_form_data": {}}
    p.update(params)
    CHARTS.append({"key": key, "id": cid, "uuid": c_uuid, "name": name, "ds": ds})
    put(f"charts/{key}_{cid}.yaml", {
        "slice_name": name, "description": desc, "certified_by": None, "certification_details": None, "viz_type": viz,
        "params": p, "query_context": None, "cache_timeout": None, "uuid": c_uuid, "version": "1.0.0",
        "dataset_uuid": DATASETS[ds]["uuid"],
    })
    return cid


def kpi(key, name, ds, m, sub, filters):
    return chart(key, name, "big_number_total", ds, {
        "metric": m, "adhoc_filters": filters, "header_font_size": 0.4, "subheader_font_size": 0.15,
        "y_axis_format": "SMART_NUMBER", "time_format": "smart_date", "subheader": sub})


TABLE = {"table_timestamp_format": "%d-%m %H:%M", "page_length": 25, "include_search": True, "show_cell_bars": False,
         "color_pn": False, "allow_rearrange_columns": True, "server_pagination": False, "percent_metrics": [],
         "temporal_columns_lookup": {}, "row_limit": 1000}


def table_raw(key, name, ds, columns, filters, order, asc=True, extra=None):
    return chart(key, name, "table", ds, {**TABLE, "query_mode": "raw", "all_columns": columns,
                                          "order_by_cols": [json.dumps([order, asc])], "adhoc_filters": filters, **(extra or {})})


def table_agg(key, name, ds, groupby, metrics, filters, sort_metric, extra=None):
    return chart(key, name, "table", ds, {**TABLE, "query_mode": "aggregate", "groupby": groupby, "metrics": metrics,
                                          "adhoc_filters": filters, "timeseries_limit_metric": sort_metric,
                                          "order_desc": True, "show_cell_bars": True, **(extra or {})})


TS = {"row_limit": 10000, "order_desc": True, "truncate_metric": True, "show_legend": True, "legendType": "scroll",
      "legendOrientation": "top", "rich_tooltip": True, "x_axis_time_format": "smart_date", "y_axis_format": "SMART_NUMBER",
      "zoomable": False, "comparison_type": "values", "annotation_layers": [], "x_axis_title_margin": 15,
      "y_axis_title_margin": 15, "y_axis_title_position": "Left", "orientation": "vertical"}

TODAY_F = sqlf("is_today = 1")

# Row 1 — today at a glance
k_planned = kpi("k_planned", "Planned today", RS, "planned", "sessions scheduled today", [TODAY_F])
k_running = kpi("k_running", "Running now", RS, "running", "meetings + webinars live", [])
k_done = kpi("k_done", "Completed today", RS, "completed", "sessions held", [TODAY_F])
k_missed = kpi("k_missed", "Not held / overdue", RS, "not_held", "today, needs follow-up", [TODAY_F])
k_people = kpi("k_people", "People today", PT, "people", "unique participants", [TODAY_F])
k_hours = kpi("k_hours", "Hours delivered today", RS, "hours_delivered", "session hours", [TODAY_F])

# Row 2 — now and next
c_now = table_raw("now_running", "Running now", RS,
                  ["zoom_account", "event_type", "topic", "host_name", "scheduled_start", "actual_start", "running_min",
                   "scheduled_min", "attendees", "join_url"],
                  [sqlf("status = 'Running'")], "running_min", False)
c_next = table_raw("next_2h", "Starting in the next 2 hours", RS,
                   ["scheduled_start", "zoom_account", "event_type", "topic", "host_name", "scheduled_min", "registrants"],
                   [sqlf(f"status = 'Upcoming' AND scheduled_start < {NOW} + INTERVAL 2 HOUR")], "scheduled_start", True)

# Row 3 — today's run sheet
c_sheet = table_raw("run_sheet_today", "Today's run sheet", RS,
                    ["activity_at", "status", "event_type", "topic", "zoom_account", "host_name", "scheduled_start",
                     "actual_start", "start_delay_min", "scheduled_min", "actual_min", "overrun_min", "attendees", "peak",
                     "avg_attendance_pct", "issues"],
                    [TODAY_F], "activity_at", True,
                    {"conditional_formatting": [
                        {"column": "start_delay_min", "operator": ">", "targetValue": 10, "colorScheme": "#E04355"},
                        {"column": "overrun_min", "operator": ">", "targetValue": 10, "colorScheme": "#FCC700"},
                        {"column": "avg_attendance_pct", "operator": "<", "targetValue": 50, "colorScheme": "#E04355"}]})

# Row 4 — accounts now + exceptions
c_accounts = table_raw("accounts_now", "Accounts right now", AC,
                       ["zoom_account", "state", "busy_now", "sessions_today", "next_start", "next_topic", "next_7_days",
                        "sync_problems", "pending_changes"], [], "zoom_account", True)
c_issues = table_raw("exceptions", "Needs attention (in selected period)", RS,
                     ["activity_at", "issues", "status", "topic", "zoom_account", "host_name", "start_delay_min",
                      "overrun_min", "attendees", "avg_attendance_pct"],
                     [tr("activity_at"), sqlf("issues != ''")], "activity_at", False)

# Row 5 — trends
c_status_day = chart("status_by_day", "Sessions per day by outcome", "echarts_timeseries_bar", RS, {
    **TS, "x_axis": "activity_at", "granularity_sqla": "activity_at", "time_grain_sqla": "P1D", "metrics": ["sessions"],
    "groupby": ["status"], "adhoc_filters": [tr("activity_at"), sqlf("status IN ('Completed', 'Not held', 'Cancelled')")],
    "stack": "Stack"})
c_hours_day = chart("hours_by_day", "Hours delivered vs planned per day", "echarts_timeseries_line", RS, {
    **TS, "x_axis": "activity_at", "granularity_sqla": "activity_at", "time_grain_sqla": "P1D",
    "metrics": ["hours_planned", "hours_delivered"], "groupby": [], "adhoc_filters": [tr("activity_at")],
    "markerEnabled": True, "markerSize": 6, "seriesType": "line"})

# Row 6 — participants
c_buckets = chart("time_buckets", "How long people stayed", "echarts_timeseries_bar", PT, {
    **TS, "x_axis": "time_bucket", "metrics": ["attendances"], "groupby": [], "adhoc_filters": [tr("joined_at")],
    "x_axis_sort_asc": True, "x_axis_sort": "time_bucket", "show_legend": False, "time_grain_sqla": None})
c_audience = chart("audience", "Internal vs external", "pie", PT, {
    "groupby": ["audience"], "metric": "people", "adhoc_filters": [tr("joined_at")], "row_limit": 10, "sort_by_metric": True,
    "show_labels": True, "show_legend": True, "label_type": "key_percent", "number_format": "SMART_NUMBER", "donut": True,
    "innerRadius": 40, "outerRadius": 70, "labels_outside": True, "legendType": "scroll", "legendOrientation": "top",
    "date_format": "smart_date"})
c_behaviour = table_agg("joining_behaviour", "Joining behaviour by session", PT, ["topic", "zoom_account"],
                        ["people", "late_joins", "early_leaves", "avg_minutes", "avg_pct"], [tr("joined_at")], "people",
                        {"row_limit": 50})

# Row 7 — completed sessions
c_completed = table_raw("completed", "Completed sessions: plan vs actual", RS,
                        ["actual_start", "event_type", "topic", "zoom_account", "host_name", "scheduled_min", "actual_min",
                         "overrun_min", "start_delay_min", "attendees", "peak", "avg_attendance_pct",
                         "avg_minutes_attended", "late_joiners", "registrants", "registrants_attended"],
                        [tr("activity_at"), sqlf("status = 'Completed'")], "actual_start", False)

# Row 8 — scorecards
c_accounts_kpi = table_agg("account_scorecard", "Account scorecard", RS, ["zoom_account"],
                           ["planned", "completed", "not_held", "cancelled", "completion_pct", "on_time_pct",
                            "hours_delivered", "attendees_sum", "avg_attendance", "avg_overrun"],
                           [tr("activity_at")], "hours_delivered")
c_hosts = table_agg("host_scorecard", "Host scorecard", RS, ["host_name", "zoom_account"],
                    ["completed", "not_held", "on_time_pct", "avg_delay", "avg_overrun", "avg_attendees", "avg_attendance",
                     "hours_delivered"], [tr("activity_at")], "hours_delivered", {"row_limit": 100})

# Row 9 — participant log
c_log = table_raw("participant_log", "Participant log", PT,
                  ["joined_at", "left_at", "participant", "email", "audience", "topic", "zoom_account", "minutes",
                   "pct_of_session", "late_join", "left_early"],
                  [tr("joined_at")], "joined_at", False, {"row_limit": 5000})

# ---------------------------------------------------------------- layout
position = {
    "DASHBOARD_VERSION_KEY": "v2",
    "ROOT_ID": {"type": "ROOT", "id": "ROOT_ID", "children": ["GRID_ID"]},
    "GRID_ID": {"type": "GRID", "id": "GRID_ID", "children": [], "parents": ["ROOT_ID"]},
    "HEADER_ID": {"id": "HEADER_ID", "type": "HEADER", "meta": {"text": "Zoom Control Room"}},
}
by_id = {c["id"]: c for c in CHARTS}


def row(n, items, height=50):
    rid = f"ROW-{n}"
    position["GRID_ID"]["children"].append(rid)
    position[rid] = {"type": "ROW", "id": rid, "children": [], "parents": ["ROOT_ID", "GRID_ID"],
                     "meta": {"background": "BACKGROUND_TRANSPARENT"}}
    for cid, width in items:
        key = f"CHART-{by_id[cid]['key']}"
        position[rid]["children"].append(key)
        position[key] = {"type": "CHART", "id": key, "children": [], "parents": ["ROOT_ID", "GRID_ID", rid],
                         "meta": {"width": width, "height": height, "chartId": cid, "uuid": by_id[cid]["uuid"],
                                  "sliceName": by_id[cid]["name"]}}


def markdown(n, text, height):
    rid, mid = f"ROW-{n}", f"MARKDOWN-{n}"
    position["GRID_ID"]["children"].append(rid)
    position[rid] = {"type": "ROW", "id": rid, "children": [mid], "parents": ["ROOT_ID", "GRID_ID"],
                     "meta": {"background": "BACKGROUND_TRANSPARENT"}}
    position[mid] = {"type": "MARKDOWN", "id": mid, "children": [], "parents": ["ROOT_ID", "GRID_ID", rid],
                     "meta": {"width": 12, "height": height, "code": text}}


markdown(0, "#### Zoom Control Room\n"
            "**Top half = today and right now** (ignores the time range). **Bottom half = the selected period** (default: last 7 days). "
            "Status: *Running*, *Completed*, *Upcoming*, *Due now* (should have started, Zoom has not reported it), "
            "*Awaiting Zoom report* (ended < 24 h ago, attendance not in yet), *Not held*, *Cancelled*. "
            "Data is as fresh as the ZoomOps sync + ClickHouse sync (typically 15–30 min); for second-by-second use the "
            "ZoomOps **Live Board** in Frappe.", 14)
row(1, [(k_planned, 2), (k_running, 2), (k_done, 2), (k_missed, 2), (k_people, 2), (k_hours, 2)], 22)
row(2, [(c_now, 7), (c_next, 5)], 40)
row(3, [(c_sheet, 12)], 70)
row(4, [(c_accounts, 5), (c_issues, 7)], 50)
row(5, [(c_status_day, 6), (c_hours_day, 6)], 50)
row(6, [(c_buckets, 4), (c_audience, 3), (c_behaviour, 5)], 50)
row(7, [(c_completed, 12)], 60)
row(8, [(c_accounts_kpi, 6), (c_hosts, 6)], 50)
row(9, [(c_log, 12)], 60)

all_ids = [c["id"] for c in CHARTS]
now_charts = [k_planned, k_running, k_done, k_missed, k_people, k_hours, c_now, c_next, c_sheet, c_accounts]
account_only = [c["id"] for c in CHARTS if c["ds"] == AC]


def nf(fid, name, ftype, column, ds, excluded, default=None):
    f = {"id": fid, "name": name, "filterType": ftype, "type": "NATIVE_FILTER", "description": "",
         "controlValues": {} if ftype == "filter_time" else {
             "enableEmptyFilter": False, "defaultToFirstItem": False, "multiSelect": True,
             "searchAllOptions": False, "inverseSelection": False},
         "targets": [{"column": {"name": column}, "datasetUuid": DATASETS[ds]["uuid"]}] if column else [{}],
         "cascadeParentIds": [], "defaultDataMask": default or {"extraFormData": {}, "filterState": {}, "ownState": {}},
         "scope": {"rootPath": ["ROOT_ID"], "excluded": excluded},
         "chartsInScope": [i for i in all_ids if i not in excluded], "tabsInScope": []}
    return f


native = [
    nf("NATIVE_FILTER-time", "Period (bottom half)", "filter_time", None, None, now_charts,
       {"extraFormData": {"time_range": "Last week"}, "filterState": {"value": "Last week"}, "ownState": {}}),
    nf("NATIVE_FILTER-account", "Meeting Account", "filter_select", "zoom_account", RS, []),
    nf("NATIVE_FILTER-type", "Type", "filter_select", "event_type", RS, account_only),
    nf("NATIVE_FILTER-host", "Host", "filter_select", "host_name", RS, account_only),
]

put("dashboards/Zoom_Control_Room_1.yaml", {
    "dashboard_title": "Zoom Control Room", "description": None, "css": "", "slug": "zoom-control-room",
    "certified_by": None, "certification_details": None, "published": True, "uuid": uid("dashboard"),
    "position": position,
    "metadata": {
        "color_scheme": "supersetColors", "refresh_frequency": 300, "expanded_slices": {},
        "label_colors": {"Meeting": "#2D8CFF", "Webinar": "#7A5AF8", "Completed": "#5AC189", "Running": "#E04355",
                         "Not held": "#FCC700", "Cancelled": "#A7A7A7", "Upcoming": "#1FA8C9",
                         "Internal": "#2D8CFF", "External": "#FF7F44"},
        "shared_label_colors": {}, "timed_refresh_immune_slices": [], "cross_filters_enabled": True,
        "default_filters": "{}", "chart_configuration": {}, "native_filter_configuration": native,
    },
    "version": "1.0.0",
})

os.makedirs(OUT, exist_ok=True)
zpath = os.path.join(OUT, ZIP_NAME)
with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
    for path, text in sorted(files.items()):
        z.writestr(path, _views(text))
print(zpath, len(files), "files,", len(CHARTS), "charts,", len(DATASETS), "datasets")
