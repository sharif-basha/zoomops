# Superset dashboard for ZoomOps (ClickHouse)

`zoomops_superset_dashboard.zip` is a Superset import bundle (Dashboards → Import) with
5 datasets, 18 charts and the **Zoom Analytics** dashboard. It reads the `v_zoom_*`
views that the `clickhouse_sync` app creates.

Regenerate after editing: `python3 gen_superset.py .` (needs PyYAML). UUIDs are stable,
so re-importing with "Overwrite" updates the existing dashboard instead of duplicating it.
