"""Generate a Superset schedule dashboard that needs only the v_online_meeting view (clickhouse_sync).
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
ZIP_NAME = sys.argv[3] if len(sys.argv) > 3 else "zoomops_schedule_dashboard.zip"
ROOT = "zoomops_schedule_dashboard"
NS = uuid.UUID("9d6c2a71-3f4e-4b8a-8f0d-6a1e5c7b9e22")  # stable uuids => re-import updates instead of duplicating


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
DB_UUID = os.environ.get("ZOOMOPS_DB_UUID") or str(uuid.uuid5(uuid.UUID("5b0e1f8e-6d1c-4a52-9a0c-2c7b4d3f2a10"), "database"))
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
    "zoomops_schedule",
    """
SELECT
    m.name AS session,
    coalesce(m.event_type, 'Meeting') AS event_type,
    m.zoom_account AS zoom_account,
    m.host AS host_id,
    m.topic AS topic,
    m.meeting_type AS schedule,
    m.start_time AS starts_at,
    m.end_time AS ends_at,
    toHour(m.start_time) AS start_hour,
    m.duration AS duration_min,
    m.sync_status AS sync_status,
    m.source AS created_from,
    m.approval_type AS registration,
    m.registrants_total AS registrants,
    m.registrants_pending AS registrants_pending,
    m.zoom_status AS zoom_status,
    if(m.start_time >= now(), 'Upcoming', 'Past') AS timing,
    m.join_url AS join_url
FROM v_online_meeting AS m
WHERE m.sync_status NOT IN ('Deleted', 'Deleted Remotely') AND m.start_time IS NOT NULL
""",
    [
        col("session", "String", "Meeting / Webinar"), col("event_type", "String", "Type"),
        col("zoom_account", "String", "Meeting Account"), col("host_id", "String", "Host (Zoom user ID)"),
        col("topic", "String", "Topic"), col("schedule", "String", "Schedule"),
        col("starts_at", "DateTime64(6)", "Starts at", dttm=True), col("ends_at", "DateTime64(6)", "Ends at", dttm=True),
        col("start_hour", "UInt8", "Start hour"), col("duration_min", "Int64", "Duration (min)"),
        col("sync_status", "String", "Sync status"), col("created_from", "String", "Created from"),
        col("registration", "String", "Registration"), col("registrants", "Int64", "Registrants"),
        col("registrants_pending", "Int64", "Awaiting approval"), col("zoom_status", "String", "Zoom status"),
        col("timing", "String", "Past / Upcoming"), col("join_url", "String", "Join URL"),
    ],
    [
        metric("sessions", "count()", "Sessions", ",d"),
        metric("meetings", "countIf(event_type = 'Meeting')", "Meetings", ",d"),
        metric("webinars", "countIf(event_type = 'Webinar')", "Webinars", ",d"),
        metric("hours", "round(sum(ifNull(duration_min, 0)) / 60, 1)", "Scheduled hours", ",.1f"),
        metric("avg_duration", "round(avg(duration_min), 1)", "Avg duration (min)", ",.1f"),
        metric("registrants_sum", "sum(ifNull(registrants, 0))", "Registrants", ",d"),
        metric("pending_sum", "sum(ifNull(registrants_pending, 0))", "Awaiting approval", ",d"),
        metric("synced", "countIf(sync_status = 'Synced')", "Synced", ",d"),
        metric("not_synced", "countIf(sync_status IN ('Pending', 'Failed', 'Conflict'))", "Pending / failed / conflict", ",d"),
        metric("accounts_used", "uniqExact(zoom_account)", "Accounts used", ",d"),
    ],
    main_dttm="starts_at",
    desc="Every meeting and webinar in ZoomOps (Online Meeting), excluding cancelled ones. Needs only v_online_meeting.",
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


DS = "zoomops_schedule"
NEXT7 = {"clause": "WHERE", "expressionType": "SQL", "sqlExpression": "starts_at >= now() AND starts_at < now() + INTERVAL 7 DAY"}
TODAY = {"clause": "WHERE", "expressionType": "SQL", "sqlExpression": "toDate(starts_at) = today()"}

TS_COMMON = {
    "time_grain_sqla": "P1D", "row_limit": 10000, "order_desc": True, "truncate_metric": True,
    "show_legend": True, "legendType": "scroll", "legendOrientation": "top", "rich_tooltip": True,
    "x_axis_time_format": "smart_date", "y_axis_format": "SMART_NUMBER", "zoomable": False,
    "comparison_type": "values", "annotation_layers": [], "forecastPeriods": 10, "forecastInterval": 0.8,
    "x_axis_title_margin": 15, "y_axis_title_margin": 15, "y_axis_title_position": "Left",
}

TABLE_COMMON = {"table_timestamp_format": "%Y-%m-%d %H:%M", "page_length": 25, "include_search": True,
                "show_cell_bars": True, "color_pn": False, "allow_rearrange_columns": True, "server_pagination": False,
                "percent_metrics": [], "temporal_columns_lookup": {}}

k1 = big("s_kpi_sessions", "Sessions in period", DS, "sessions", "meetings + webinars", "starts_at")
k2 = big("s_kpi_hours", "Scheduled hours", DS, "hours", "hours booked", "starts_at")
k3 = big("s_kpi_today", "Today", DS, "sessions", "sessions today", None, [TODAY])
k4 = big("s_kpi_next7", "Next 7 days", DS, "sessions", "upcoming sessions", None, [NEXT7])
k5 = big("s_kpi_webinars", "Webinars in period", DS, "webinars", "webinars", "starts_at")
k6 = big("s_kpi_registrants", "Webinar registrants", DS, "registrants_sum", "in period", "starts_at")

c1 = chart("s_hours_day", "Scheduled hours per day, by account", "echarts_timeseries_bar", DS, {
    **TS_COMMON, "x_axis": "starts_at", "granularity_sqla": "starts_at", "metrics": ["hours"],
    "groupby": ["zoom_account"], "adhoc_filters": [tr_filter("starts_at")], "stack": "Stack", "orientation": "vertical",
})
c2 = chart("s_type_split", "Meetings vs webinars", "pie", DS, {
    "groupby": ["event_type"], "metric": "sessions", "adhoc_filters": [tr_filter("starts_at")], "row_limit": 10,
    "sort_by_metric": True, "show_labels": True, "show_legend": True, "label_type": "key_percent",
    "number_format": "SMART_NUMBER", "donut": True, "innerRadius": 40, "outerRadius": 70, "labels_outside": True,
    "legendType": "scroll", "legendOrientation": "top", "date_format": "smart_date",
})
c3 = chart("s_sessions_day", "Sessions per day, meetings vs webinars", "echarts_timeseries_line", DS, {
    **TS_COMMON, "x_axis": "starts_at", "granularity_sqla": "starts_at", "metrics": ["sessions"],
    "groupby": ["event_type"], "adhoc_filters": [tr_filter("starts_at")], "markerEnabled": True, "markerSize": 6,
    "seriesType": "line",
})
c4 = chart("s_account_pie", "Sessions by account", "pie", DS, {
    "groupby": ["zoom_account"], "metric": "sessions", "adhoc_filters": [tr_filter("starts_at")], "row_limit": 50,
    "sort_by_metric": True, "show_labels": True, "show_legend": True, "label_type": "key_value",
    "number_format": "SMART_NUMBER", "donut": False, "outerRadius": 70, "labels_outside": True,
    "legendType": "scroll", "legendOrientation": "right", "date_format": "smart_date",
})
c5 = chart("s_account_summary", "Account summary", "table", DS, {
    **TABLE_COMMON, "query_mode": "aggregate", "groupby": ["zoom_account"],
    "metrics": ["sessions", "meetings", "webinars", "hours", "avg_duration", "registrants_sum", "pending_sum",
                "synced", "not_synced"],
    "adhoc_filters": [tr_filter("starts_at")], "timeseries_limit_metric": "hours", "order_desc": True, "row_limit": 1000,
})
c6 = chart("s_upcoming", "Upcoming in the next 7 days", "table", DS, {
    **TABLE_COMMON, "query_mode": "raw", "show_cell_bars": False,
    "all_columns": ["starts_at", "event_type", "topic", "zoom_account", "duration_min", "registrants", "sync_status"],
    "order_by_cols": [json.dumps(["starts_at", True])], "row_limit": 500, "adhoc_filters": [NEXT7],
})
c7 = chart("s_start_hour", "When sessions start (hour of day)", "echarts_timeseries_bar", DS, {
    **TS_COMMON, "x_axis": "start_hour", "metrics": ["sessions"], "groupby": [],
    "adhoc_filters": [tr_filter("starts_at")], "orientation": "vertical", "x_axis_sort_asc": True,
    "x_axis_sort": "start_hour", "show_legend": False, "time_grain_sqla": None,
})
c8 = chart("s_webinars", "Webinar registrations", "table", DS, {
    **TABLE_COMMON, "query_mode": "raw", "show_cell_bars": True,
    "all_columns": ["starts_at", "topic", "zoom_account", "registration", "registrants", "registrants_pending"],
    "order_by_cols": [json.dumps(["starts_at", False])], "row_limit": 200,
    "adhoc_filters": [tr_filter("starts_at"),
                      {"clause": "WHERE", "expressionType": "SQL", "sqlExpression": "event_type = 'Webinar'"}],
})
c9 = chart("s_sync_status", "Sync status by account", "table", DS, {
    **TABLE_COMMON, "query_mode": "aggregate", "groupby": ["zoom_account", "sync_status"], "metrics": ["sessions"],
    "adhoc_filters": [], "timeseries_limit_metric": "sessions", "order_desc": True, "row_limit": 500,
})
c10 = chart("s_all_sessions", "All sessions in period", "table", DS, {
    **TABLE_COMMON, "query_mode": "raw", "show_cell_bars": False,
    "all_columns": ["starts_at", "event_type", "topic", "zoom_account", "schedule", "duration_min", "created_from", "sync_status"],
    "order_by_cols": [json.dumps(["starts_at", False])], "row_limit": 1000, "adhoc_filters": [tr_filter("starts_at")],
})

# ---------------------------------------------------------------- dashboard layout
position = {
    "DASHBOARD_VERSION_KEY": "v2",
    "ROOT_ID": {"type": "ROOT", "id": "ROOT_ID", "children": ["GRID_ID"]},
    "GRID_ID": {"type": "GRID", "id": "GRID_ID", "children": [], "parents": ["ROOT_ID"]},
    "HEADER_ID": {"id": "HEADER_ID", "type": "HEADER", "meta": {"text": "Zoom Schedule"}},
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


markdown(0, "#### Zoom schedule · all accounts\\nFilters on the left: **Meeting Account**, **Type**, **Time range**. "
            "'Today', 'Next 7 days', the upcoming list and sync status ignore the time range. "
            "Built on v_online_meeting only; attendance analytics need the other ZoomOps tables synced to ClickHouse.", 10)
row(1, [(k1, 2), (k2, 2), (k3, 2), (k4, 2), (k5, 2), (k6, 2)], 22)
row(2, [(c1, 8), (c2, 4)])
row(3, [(c3, 6), (c4, 6)])
row(4, [(c5, 12)], 45)
row(5, [(c6, 7), (c7, 5)])
row(6, [(c8, 6), (c9, 6)])
row(7, [(c10, 12)], 60)

all_ids = [c["id"] for c in CHARTS]
no_time = [k3, k4, c6, c9]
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
    native_filter("NATIVE_FILTER-account", "Meeting Account", "filter_select", "zoom_account", DS, [],
                  control={"enableEmptyFilter": False, "defaultToFirstItem": False, "multiSelect": True,
                           "searchAllOptions": False, "inverseSelection": False}),
    native_filter("NATIVE_FILTER-type", "Type", "filter_select", "event_type", DS, [],
                  control={"enableEmptyFilter": False, "defaultToFirstItem": False, "multiSelect": True,
                           "searchAllOptions": False, "inverseSelection": False}),
]

put("dashboards/Zoom_Schedule_1.yaml", {
    "dashboard_title": "Zoom Schedule",
    "description": None,
    "css": "",
    "slug": "zoom-schedule",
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
