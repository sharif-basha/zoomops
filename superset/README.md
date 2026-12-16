# Superset dashboard for ZoomOps (ClickHouse)

`zoomops_superset_dashboard.zip` is a Superset import bundle (Dashboards → Import) with
5 datasets, 18 charts and the **Zoom Analytics** dashboard. It reads the `v_zoom_*`
views that the `clickhouse_sync` app creates.

Regenerate after editing: `python3 gen_superset.py .` (needs PyYAML). UUIDs are stable,
so re-importing with "Overwrite" updates the existing dashboard instead of duplicating it.

## Zoom Control Room (operations dashboard)

`gen_superset_control.py` builds **Zoom Control Room**: today at a glance, running now, next 2 hours,
today's run sheet (plan vs actual), accounts busy/free, sessions needing attention, outcome trends,
participant time-in-session and joining behaviour, account and host scorecards, participant log.

Needs the ClickHouse views `v_online_meeting`, `v_meeting_instance`, `v_meeting_participant_session`, `v_meeting_host`.
Bind to an existing Superset connection with `ZOOMOPS_DB_UUID`, `ZOOMOPS_DB_NAME`, `ZOOMOPS_SCHEMA`
(and `ZOOMOPS_TZ` for the business time zone, default Asia/Kolkata).
