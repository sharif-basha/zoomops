"""Generate a Superset (v1 import format) dashboard bundle for ZoomOps data in ClickHouse.

Reads the reporting views that clickhouse_sync creates (v_online_meeting, v_meeting_*, …).
Run: python3 gen_superset.py OUTPUT_DIR
"""
import json
import os
import re
import sys
import uuid
import zipfile

import yaml

OUT = sys.argv[1]
# Optional 2nd argument: SQLAlchemy URI of your ClickHouse (password part is replaced by Superset's prompt)
URI = sys.argv[2] if len(sys.argv) > 2 else "clickhousedb://default:XXXXXXXXXX@clickhouse-host:8123/erp_warehouse"
ZIP_NAME = sys.argv[3] if len(sys.argv) > 3 else "zoomops_superset_dashboard.zip"
ROOT = "zoomops_superset_dashboard"
NS = uuid.UUID("5b0e1f8e-6d1c-4a52-9a0c-2c7b4d3f2a10")  # stable uuids => re-import updates instead of duplicating


def uid(name):
    return str(uuid.uuid5(NS, name))


# Bind to an existing Superset connection: set ZOOMOPS_DB_UUID / ZOOMOPS_DB_NAME / ZOOMOPS_SCHEMA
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
DB_UUID = os.environ.get("ZOOMOPS_DB_UUID") or uid("database")
DB_NAME = os.environ.get("ZOOMOPS_DB_NAME") or "ZoomOps ClickHouse"
SCHEMA = os.environ.get("ZOOMOPS_SCHEMA") or None
TS = "2026-12-07T13:00:00.000000+00:00"

files = {}


def put(path, data):
    files[f"{ROOT}/{path}"] = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1000)


# ---------------------------------------------------------------- database
put("metadata.yaml", {"version": "1.0.0", "type": "Dashboard", "timestamp": TS})
DB_FILE = "".join(ch if ch.isalnum() else "_" for ch in DB_NAME).strip("_")
put(f"databases/{DB_FILE}.yaml", {
    "database_name": DB_NAME,
    # Edit host / port / database after import (Settings -> Database Connections)
    "sqlalchemy_uri": URI,
    "cache_timeout": None,
    "expose_in_sqllab": True,
    "allow_run_async": False,
    "allow_ctas": False,
    "allow_cvas": False,
    "allow_dml": False,
    "extra": {"allows_virtual_table_explore": True, "metadata_params": {}, "engine_params": {}},
    "uuid": DB_UUID,
    "version": "1.0.0",
})


# ---------------------------------------------------------------- datasets
def col(name, typ, label=None, dttm=False):
    return {
        "column_name": name, "verbose_name": label, "is_dttm": dttm, "is_active": True, "type": typ,
        "groupby": True, "filterable": True, "expression": None, "description": None,
        "python_date_format": None, "extra": {},
    }


def metric(name, expr, label, fmt=None, desc=None):
    return {
        "metric_name": name, "verbose_name": label, "metric_type": None, "expression": expr,
        "description": desc, "d3format": fmt, "extra": {}, "warning_text": None,
    }


DATASETS = {}


def dataset(key, sql, columns, metrics, main_dttm=None, desc=None):
    d_uuid = uid("dataset:" + key)
    DATASETS[key] = {"uuid": d_uuid, "id": len(DATASETS) + 1, "dttm": main_dttm}
    put(f"datasets/{DB_FILE}/{key}.yaml", {
        "table_name": key,
        "main_dttm_col": main_dttm,
        "description": desc,
        "default_endpoint": None,
        "offset": 0,
        "cache_timeout": None,
        "schema": SCHEMA,
        "sql": sql.strip() + "\n",
        "params": None,
        "template_params": None,
        "filter_select_enabled": True,
        "fetch_values_predicate": None,
        "extra": None,
        "uuid": d_uuid,
        "metrics": metrics,
        "columns": columns,
        "version": "1.0.0",
        "database_uuid": DB_UUID,
    })


dataset(
    "zoomops_sessions_held",
    """
SELECT
    i.name AS run_id,
    coalesce(i.event_type, 'Meeting') AS event_type,
    i.zoom_account AS zoom_account,
    coalesce(h.display_name, h.email, i.host) AS host_name,
    i.topic AS topic,
    i.zoom_meeting AS session,
    i.actual_start AS started_at,
    i.actual_end AS ended_at,
    toHour(i.actual_start) AS start_hour,
    i.status AS status,
    i.duration_min AS duration_min,
    i.unique_participants AS attendees,
    i.peak_concurrency AS peak_concurrency,
    i.total_participant_minutes AS participant_minutes,
    i.avg_attendance_minutes AS avg_attendance_minutes,
    i.avg_attendance_percent AS avg_attendance_percent,
    i.late_joiners AS late_joiners,
    i.start_delay_minutes AS start_delay_minutes,
    i.registrants_approved AS registrants_approved,
    i.registrants_attended AS registrants_attended
FROM v_meeting_instance AS i
LEFT JOIN v_meeting_host AS h ON h.name = i.host
WHERE i.actual_start IS NOT NULL
""",
    [
        col("run_id", "String", "Run"), col("event_type", "String", "Type"),
        col("zoom_account", "String", "Meeting Account"), col("host_name", "String", "Host"),
        col("topic", "String", "Topic"), col("session", "String", "Meeting / Webinar"),
        col("started_at", "DateTime64(6)", "Started at", dttm=True), col("ended_at", "DateTime64(6)", "Ended at", dttm=True),
        col("start_hour", "UInt8", "Start hour"), col("status", "String", "Status"),
        col("duration_min", "Float64", "Duration (min)"), col("attendees", "Int64", "Attendees"),
        col("peak_concurrency", "Int64", "Peak concurrency"), col("participant_minutes", "Float64", "Participant minutes"),
        col("avg_attendance_minutes", "Float64", "Avg time attended (min)"),
        col("avg_attendance_percent", "Float64", "Avg attendance %"), col("late_joiners", "Int64", "Late joiners"),
        col("start_delay_minutes", "Float64", "Start delay (min)"),
        col("registrants_approved", "Int64", "Approved registrants"), col("registrants_attended", "Int64", "Registrants attended"),
    ],
    [
        metric("sessions_held", "count()", "Sessions held", ",d"),
        metric("meetings_held", "countIf(event_type = 'Meeting')", "Meetings held", ",d"),
        metric("webinars_held", "countIf(event_type = 'Webinar')", "Webinars held", ",d"),
        metric("session_hours", "round(sum(ifNull(duration_min, 0)) / 60, 1)", "Session hours", ",.1f"),
        metric("attendees_sum", "sum(ifNull(attendees, 0))", "Attendees (sum per session)", ",d"),
        metric("participant_hours", "round(sum(ifNull(participant_minutes, 0)) / 60, 1)", "Participant hours", ",.1f"),
        metric("avg_attendees", "round(avg(attendees), 1)", "Avg attendees per session", ",.1f"),
        metric("avg_duration", "round(avg(duration_min), 1)", "Avg duration (min)", ",.1f"),
        metric("avg_attendance_pct", "round(avg(avg_attendance_percent), 1)", "Avg attendance %", ".1f"),
        metric("peak_max", "max(peak_concurrency)", "Largest audience", ",d"),
        metric("avg_start_delay", "round(avg(start_delay_minutes), 1)", "Avg start delay (min)", ".1f"),
        metric("late_joiners_sum", "sum(ifNull(late_joiners, 0))", "Late joiners", ",d"),
    ],
    main_dttm="started_at",
    desc="One row per meeting or webinar that actually ran (Meeting Instance).",
)

dataset(
    "zoomops_scheduled_sessions",
    """
SELECT
    m.name AS session,
    coalesce(m.event_type, 'Meeting') AS event_type,
    m.zoom_account AS zoom_account,
    coalesce(h.display_name, h.email, m.host) AS host_name,
    m.topic AS topic,
    m.meeting_type AS schedule,
    m.start_time AS starts_at,
    m.end_time AS ends_at,
    m.duration AS duration_min,
    m.sync_status AS sync_status,
    m.source AS created_from,
    m.approval_type AS registration,
    m.registrants_total AS registrants,
    m.registrants_pending AS registrants_pending,
    m.join_url AS join_url
FROM v_online_meeting AS m
LEFT JOIN v_meeting_host AS h ON h.name = m.host
WHERE m.sync_status NOT IN ('Deleted', 'Deleted Remotely')
""",
    [
        col("session", "String", "Meeting / Webinar"), col("event_type", "String", "Type"),
        col("zoom_account", "String", "Meeting Account"), col("host_name", "String", "Host"), col("topic", "String", "Topic"),
        col("schedule", "String", "Schedule"), col("starts_at", "DateTime64(6)", "Starts at", dttm=True),
        col("ends_at", "DateTime64(6)", "Ends at", dttm=True), col("duration_min", "Int64", "Duration (min)"),
        col("sync_status", "String", "Sync status"), col("created_from", "String", "Created from"),
        col("registration", "String", "Registration"), col("registrants", "Int64", "Registrants"),
        col("registrants_pending", "Int64", "Awaiting approval"), col("join_url", "String", "Join URL"),
    ],
    [
        metric("scheduled_count", "count()", "Scheduled sessions", ",d"),
        metric("scheduled_hours", "round(sum(ifNull(duration_min, 0)) / 60, 1)", "Scheduled hours", ",.1f"),
    ],
    main_dttm="starts_at",
    desc="Every meeting and webinar in ZoomOps (Online Meeting), excluding cancelled ones.",
)

dataset(
    "zoomops_participants",
    """
SELECT
    s.name AS row_id,
    i.zoom_account AS zoom_account,
    coalesce(i.event_type, 'Meeting') AS event_type,
    i.topic AS topic,
    i.name AS run_id,
    coalesce(nullIf(s.display_name, ''), s.user_email, 'Unknown') AS participant,
    lower(s.user_email) AS email,
    coalesce(nullIf(lower(s.user_email), ''), lower(s.display_name)) AS person_key,
    if(s.internal_user = 1, 'Internal', 'External') AS audience,
    s.join_time AS joined_at,
    s.leave_time AS left_at,
    round(ifNull(s.duration_sec, 0) / 60, 1) AS minutes
FROM v_meeting_participant_session AS s
INNER JOIN v_meeting_instance AS i ON i.name = s.meeting_instance
""",
    [
        col("row_id", "String", "Row"), col("zoom_account", "String", "Meeting Account"), col("event_type", "String", "Type"),
        col("topic", "String", "Topic"), col("run_id", "String", "Run"), col("participant", "String", "Participant"),
        col("email", "String", "Email"), col("person_key", "String", "Person"), col("audience", "String", "Internal / External"),
        col("joined_at", "DateTime64(6)", "Joined at", dttm=True), col("left_at", "DateTime64(6)", "Left at", dttm=True),
        col("minutes", "Float64", "Minutes"),
    ],
    [
        metric("unique_people", "uniqExact(person_key)", "Unique attendees", ",d"),
        metric("join_sessions", "count()", "Join sessions", ",d"),
        metric("sessions_attended", "uniqExact(run_id)", "Sessions attended", ",d"),
        metric("hours_attended", "round(sum(minutes) / 60, 1)", "Hours attended", ",.1f"),
    ],
    main_dttm="joined_at",
    desc="One row per join/leave of one participant (Meeting Participant Session).",
)

dataset(
    "zoomops_webinar_registrants",
    """
SELECT
    r.name AS row_id,
    'Webinar' AS event_type,
    w.zoom_account AS zoom_account,
    w.topic AS topic,
    r.zoom_webinar AS session,
    w.start_time AS webinar_start,
    r.full_name AS registrant,
    lower(r.email) AS email,
    r.status AS status,
    r.attended AS attended,
    r.attended_minutes AS attended_minutes,
    r.registered_at AS registered_at
FROM v_webinar_registrant AS r
LEFT JOIN v_online_meeting AS w ON w.name = r.zoom_webinar
""",
    [
        col("row_id", "String", "Row"), col("event_type", "String", "Type"), col("zoom_account", "String", "Meeting Account"),
        col("topic", "String", "Webinar"), col("session", "String", "Webinar ID"),
        col("webinar_start", "DateTime64(6)", "Webinar start", dttm=True), col("registrant", "String", "Registrant"),
        col("email", "String", "Email"), col("status", "String", "Status"), col("attended", "UInt8", "Attended"),
        col("attended_minutes", "Float64", "Minutes attended"), col("registered_at", "DateTime64(6)", "Registered at", dttm=True),
    ],
    [
        metric("registered", "count()", "Registered", ",d"),
        metric("approved", "countIf(status = 'Approved')", "Approved", ",d"),
        metric("pending", "countIf(status = 'Pending')", "Awaiting approval", ",d"),
        metric("attended_count", "countIf(attended = 1)", "Attended", ",d"),
        metric("no_show_pct",
               "round(100 * (1 - countIf(attended = 1 AND status = 'Approved') / nullIf(countIf(status = 'Approved'), 0)), 1)",
               "No-show %", ".1f", "Approved registrants who did not join, as % of approved"),
        metric("avg_minutes_attended", "round(avgIf(attended_minutes, attended = 1), 1)", "Avg minutes attended", ".1f"),
    ],
    main_dttm="webinar_start",
    desc="Webinar registrants with approval status and whether they attended.",
)

dataset(
    "zoomops_host_utilisation",
    """
SELECT
    h.zoom_account AS zoom_account,
    coalesce(h.display_name, h.email) AS host_name,
    h.email AS email,
    h.user_type AS licence,
    if(h.webinar_licence = 1, 'Yes', 'No') AS webinar_licence,
    countIf(i.actual_start >= now() - INTERVAL 30 DAY) AS sessions_30d,
    round(sumIf(ifNull(i.duration_min, 0), i.actual_start >= now() - INTERVAL 30 DAY) / 60, 1) AS hours_30d,
    max(i.actual_start) AS last_session
FROM v_meeting_host AS h
LEFT JOIN v_meeting_instance AS i ON i.host = h.name
GROUP BY zoom_account, host_name, email, licence, webinar_licence
""",
    [
        col("zoom_account", "String", "Meeting Account"), col("host_name", "String", "Host"), col("email", "String", "Email"),
        col("licence", "String", "Licence"), col("webinar_licence", "String", "Webinar licence"),
        col("sessions_30d", "UInt64", "Sessions (30 days)"), col("hours_30d", "Float64", "Hours (30 days)"),
        col("last_session", "DateTime64(6)", "Last session", dttm=True),
    ],
    [metric("hosts", "count()", "Hosts", ",d"),
     metric("idle_licensed", "countIf(licence = 'Licensed' AND sessions_30d = 0)", "Licensed hosts idle 30 days", ",d")],
    main_dttm=None,
    desc="Every Zoom host with activity in the last 30 days (licence utilisation).",
)

# ---------------------------------------------------------------- charts
CHARTS = []


def tr_filter(column):
    return {"clause": "WHERE", "comparator": "No filter", "expressionType": "SIMPLE",
            "operator": "TEMPORAL_RANGE", "subject": column}


def chart(key, name, viz, ds, params, desc=None):
    cid = len(CHARTS) + 1
    c_uuid = uid("chart:" + key)
    d = DATASETS[ds]
    p = {"datasource": f"{d['id']}__table", "viz_type": viz, "color_scheme": "supersetColors", "extra_form_data": {}}
    p.update(params)
    CHARTS.append({"key": key, "id": cid, "uuid": c_uuid, "name": name, "ds": ds})
    put(f"charts/{key}_{cid}.yaml", {
        "slice_name": name, "description": desc, "certified_by": None, "certification_details": None,
        "viz_type": viz, "params": p, "query_context": None, "cache_timeout": None,
        "uuid": c_uuid, "version": "1.0.0", "dataset_uuid": d["uuid"],
    })
    return cid


def big(key, name, ds, metric_name, subheader, time_col, extra_filters=None, fmt="SMART_NUMBER"):
    filters = [tr_filter(time_col)] if time_col else []
    filters += extra_filters or []
    return chart(key, name, "big_number_total", ds, {
        "metric": metric_name, "adhoc_filters": filters, "header_font_size": 0.4,
        "subheader_font_size": 0.15, "y_axis_format": fmt, "time_format": "smart_date", "subheader": subheader,
    })


k_sessions = big("kpi_sessions", "Sessions held", "zoomops_sessions_held", "sessions_held", "meetings + webinars", "started_at")
k_hours = big("kpi_hours", "Session hours", "zoomops_sessions_held", "session_hours", "hours in Zoom", "started_at")
k_people = big("kpi_people", "Unique attendees", "zoomops_participants", "unique_people", "different people", "joined_at")
k_att = big("kpi_attendance", "Avg attendance %", "zoomops_sessions_held", "avg_attendance_pct", "of each session's length", "started_at")
k_upcoming = big("kpi_upcoming", "Upcoming (next 7 days)", "zoomops_scheduled_sessions", "scheduled_count", "scheduled sessions", None,
                 [{"clause": "WHERE", "expressionType": "SQL",
                   "sqlExpression": "starts_at >= now() AND starts_at < now() + INTERVAL 7 DAY"}])
k_noshow = big("kpi_noshow", "Webinar no-show %", "zoomops_webinar_registrants", "no_show_pct", "approved but never joined", "webinar_start")

TS_COMMON = {
    "time_grain_sqla": "P1D", "row_limit": 10000, "order_desc": True, "truncate_metric": True,
    "show_legend": True, "legendType": "scroll", "legendOrientation": "top", "rich_tooltip": True,
    "x_axis_time_format": "smart_date", "y_axis_format": "SMART_NUMBER", "zoomable": False,
    "comparison_type": "values", "annotation_layers": [], "forecastPeriods": 10, "forecastInterval": 0.8,
    "x_axis_title_margin": 15, "y_axis_title_margin": 15, "y_axis_title_position": "Left",
}

c_hours_day = chart("hours_by_day", "Session hours per day, by account", "echarts_timeseries_bar", "zoomops_sessions_held", {
    **TS_COMMON, "x_axis": "started_at", "granularity_sqla": "started_at", "metrics": ["session_hours"],
    "groupby": ["zoom_account"], "adhoc_filters": [tr_filter("started_at")], "stack": "Stack", "orientation": "vertical",
})
c_type_pie = chart("type_split", "Meetings vs webinars", "pie", "zoomops_sessions_held", {
    "groupby": ["event_type"], "metric": "sessions_held", "adhoc_filters": [tr_filter("started_at")], "row_limit": 10,
    "sort_by_metric": True, "show_labels": True, "show_legend": True, "label_type": "key_percent",
    "number_format": "SMART_NUMBER", "donut": True, "innerRadius": 40, "outerRadius": 70, "labels_outside": True,
    "legendType": "scroll", "legendOrientation": "top", "date_format": "smart_date",
})
c_att_line = chart("attendees_by_day", "Attendees per day", "echarts_timeseries_line", "zoomops_sessions_held", {
    **TS_COMMON, "x_axis": "started_at", "granularity_sqla": "started_at", "metrics": ["attendees_sum"],
    "groupby": ["event_type"], "adhoc_filters": [tr_filter("started_at")], "markerEnabled": True, "markerSize": 6,
    "seriesType": "line",
})
c_acc_pie = chart("hours_by_account", "Session hours by account", "pie", "zoomops_sessions_held", {
    "groupby": ["zoom_account"], "metric": "session_hours", "adhoc_filters": [tr_filter("started_at")], "row_limit": 50,
    "sort_by_metric": True, "show_labels": True, "show_legend": True, "label_type": "key_value",
    "number_format": ",.1f", "donut": False, "outerRadius": 70, "labels_outside": True,
    "legendType": "scroll", "legendOrientation": "right", "date_format": "smart_date",
})
TABLE_COMMON = {"table_timestamp_format": "%Y-%m-%d %H:%M", "page_length": 25, "include_search": True,
                "show_cell_bars": True, "color_pn": False, "allow_rearrange_columns": True, "server_pagination": False,
                "percent_metrics": [], "temporal_columns_lookup": {}}
c_acc_table = chart("account_summary", "Account summary", "table", "zoomops_sessions_held", {
    **TABLE_COMMON, "query_mode": "aggregate", "groupby": ["zoom_account"],
    "metrics": ["sessions_held", "meetings_held", "webinars_held", "session_hours", "attendees_sum",
                "avg_attendees", "avg_duration", "avg_attendance_pct", "peak_max", "avg_start_delay"],
    "adhoc_filters": [tr_filter("started_at")], "timeseries_limit_metric": "session_hours", "order_desc": True,
    "row_limit": 1000,
})
c_upcoming = chart("upcoming", "Upcoming in the next 7 days", "table", "zoomops_scheduled_sessions", {
    **TABLE_COMMON, "query_mode": "raw", "show_cell_bars": False,
    "all_columns": ["starts_at", "event_type", "topic", "zoom_account", "host_name", "duration_min", "registrants", "sync_status"],
    "order_by_cols": [json.dumps(["starts_at", True])], "row_limit": 500,
    "adhoc_filters": [{"clause": "WHERE", "expressionType": "SQL",
                       "sqlExpression": "starts_at >= now() AND starts_at < now() + INTERVAL 7 DAY"}],
})
c_hour_bar = chart("start_hour", "When sessions start (hour of day)", "echarts_timeseries_bar", "zoomops_sessions_held", {
    **TS_COMMON, "x_axis": "start_hour", "metrics": ["sessions_held"], "groupby": [],
    "adhoc_filters": [tr_filter("started_at")], "orientation": "vertical", "x_axis_sort_asc": True,
    "x_axis_sort": "start_hour", "show_legend": False, "time_grain_sqla": None,
})
c_hosts = chart("top_hosts", "Top hosts", "table", "zoomops_sessions_held", {
    **TABLE_COMMON, "query_mode": "aggregate", "groupby": ["host_name", "zoom_account"],
    "metrics": ["sessions_held", "session_hours", "attendees_sum", "avg_attendance_pct"],
    "adhoc_filters": [tr_filter("started_at")], "timeseries_limit_metric": "session_hours", "order_desc": True,
    "row_limit": 25,
})
c_people = chart("top_participants", "Most active participants", "table", "zoomops_participants", {
    **TABLE_COMMON, "query_mode": "aggregate", "groupby": ["participant", "email", "audience"],
    "metrics": ["sessions_attended", "hours_attended"], "adhoc_filters": [tr_filter("joined_at")],
    "timeseries_limit_metric": "hours_attended", "order_desc": True, "row_limit": 25,
})
c_webinars = chart("webinar_attendance", "Webinar registration vs attendance", "table", "zoomops_webinar_registrants", {
    **TABLE_COMMON, "query_mode": "aggregate", "groupby": ["topic", "zoom_account"],
    "metrics": ["registered", "approved", "pending", "attended_count", "no_show_pct", "avg_minutes_attended"],
    "adhoc_filters": [tr_filter("webinar_start")], "timeseries_limit_metric": "registered", "order_desc": True,
    "row_limit": 100,
})
c_runs = chart("recent_runs", "Recent sessions", "table", "zoomops_sessions_held", {
    **TABLE_COMMON, "query_mode": "raw", "show_cell_bars": False,
    "all_columns": ["started_at", "event_type", "topic", "zoom_account", "host_name", "duration_min", "attendees",
                    "peak_concurrency", "avg_attendance_percent", "start_delay_minutes"],
    "order_by_cols": [json.dumps(["started_at", False])], "adhoc_filters": [tr_filter("started_at")], "row_limit": 200,
})
c_util = chart("host_utilisation", "Host licence utilisation (last 30 days)", "table", "zoomops_host_utilisation", {
    **TABLE_COMMON, "query_mode": "raw",
    "all_columns": ["host_name", "email", "zoom_account", "licence", "webinar_licence", "sessions_30d", "hours_30d", "last_session"],
    "order_by_cols": [json.dumps(["sessions_30d", False])], "adhoc_filters": [], "row_limit": 500,
})

# ---------------------------------------------------------------- dashboard layout
position = {
    "DASHBOARD_VERSION_KEY": "v2",
    "ROOT_ID": {"type": "ROOT", "id": "ROOT_ID", "children": ["GRID_ID"]},
    "GRID_ID": {"type": "GRID", "id": "GRID_ID", "children": [], "parents": ["ROOT_ID"]},
    "HEADER_ID": {"id": "HEADER_ID", "type": "HEADER", "meta": {"text": "Zoom Analytics"}},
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
                         "meta": {"width": width, "height": height, "chartId": cid,
                                  "uuid": by_id[cid]["uuid"], "sliceName": by_id[cid]["name"]}}


def markdown(n, text, height=12):
    rid = f"ROW-{n}"
    mid = f"MARKDOWN-{n}"
    position["GRID_ID"]["children"].append(rid)
    position[rid] = {"type": "ROW", "id": rid, "children": [mid], "parents": ["ROOT_ID", "GRID_ID"],
                     "meta": {"background": "BACKGROUND_TRANSPARENT"}}
    position[mid] = {"type": "MARKDOWN", "id": mid, "children": [], "parents": ["ROOT_ID", "GRID_ID", rid],
                     "meta": {"width": 12, "height": height, "code": text}}


markdown(0, "#### Zoom Analytics · all accounts\nUse the filters on the left: **Meeting Account**, **Type** and **Time range**. "
            "Upcoming sessions and host utilisation ignore the time range. Data comes from ClickHouse (synced from ZoomOps).", 10)
row(1, [(k_sessions, 2), (k_hours, 2), (k_people, 2), (k_att, 2), (k_upcoming, 2), (k_noshow, 2)], 22)
row(2, [(c_hours_day, 8), (c_type_pie, 4)])
row(3, [(c_att_line, 6), (c_acc_pie, 6)])
row(4, [(c_acc_table, 12)], 45)
row(5, [(c_upcoming, 7), (c_hour_bar, 5)])
row(6, [(c_hosts, 6), (c_people, 6)])
row(7, [(c_webinars, 6), (c_runs, 6)], 60)
row(8, [(c_util, 12)], 45)

all_ids = [c["id"] for c in CHARTS]
no_type = [c["id"] for c in CHARTS if c["ds"] == "zoomops_host_utilisation"]
no_time = [k_upcoming, c_upcoming, c_util]


def native_filter(fid, name, ftype, column, ds, excluded, default=None, control=None):
    f = {
        "id": fid, "name": name, "filterType": ftype, "type": "NATIVE_FILTER", "description": "",
        "controlValues": control or {}, "targets": [], "cascadeParentIds": [],
        "defaultDataMask": {"extraFormData": {}, "filterState": {}, "ownState": {}},
        "scope": {"rootPath": ["ROOT_ID"], "excluded": excluded}, "chartsInScope": [i for i in all_ids if i not in excluded],
        "tabsInScope": [],
    }
    if column:
        f["targets"] = [{"column": {"name": column}, "datasetUuid": DATASETS[ds]["uuid"]}]
    else:
        f["targets"] = [{}]
    if default:
        f["defaultDataMask"] = default
    return f


native = [
    native_filter("NATIVE_FILTER-time", "Time range", "filter_time", None, None, no_time,
                  default={"extraFormData": {"time_range": "Last month"}, "filterState": {"value": "Last month"}, "ownState": {}}),
    native_filter("NATIVE_FILTER-account", "Meeting Account", "filter_select", "zoom_account", "zoomops_scheduled_sessions", [],
                  control={"enableEmptyFilter": False, "defaultToFirstItem": False, "multiSelect": True,
                           "searchAllOptions": False, "inverseSelection": False}),
    native_filter("NATIVE_FILTER-type", "Type", "filter_select", "event_type", "zoomops_scheduled_sessions", no_type,
                  control={"enableEmptyFilter": False, "defaultToFirstItem": False, "multiSelect": True,
                           "searchAllOptions": False, "inverseSelection": False}),
]

put("dashboards/Zoom_Analytics_1.yaml", {
    "dashboard_title": "Zoom Analytics",
    "description": None,
    "css": "",
    "slug": "zoom-analytics",
    "certified_by": None,
    "certification_details": None,
    "published": True,
    "uuid": uid("dashboard"),
    "position": position,
    "metadata": {
        "color_scheme": "supersetColors",
        "refresh_frequency": 300,
        "expanded_slices": {},
        "label_colors": {"Meeting": "#2D8CFF", "Webinar": "#7A5AF8"},
        "shared_label_colors": {},
        "timed_refresh_immune_slices": [],
        "cross_filters_enabled": True,
        "default_filters": "{}",
        "chart_configuration": {},
        "native_filter_configuration": native,
    },
    "version": "1.0.0",
})

os.makedirs(OUT, exist_ok=True)
zpath = os.path.join(OUT, ZIP_NAME)
with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
    for path, text in sorted(files.items()):
        z.writestr(path, _views(text))
print(zpath, len(files), "files,", len(CHARTS), "charts,", len(DATASETS), "datasets")
