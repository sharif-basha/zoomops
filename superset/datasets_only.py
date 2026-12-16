"""Make a datasets-only Superset import bundle from a dashboard bundle.

Superset's dashboard import does not overwrite datasets that already exist, so after a dataset's
SQL changes (for example the 2.0 view names), import this bundle under Datasets → Import with
"Overwrite" ticked, then import the dashboard bundle.

    python3 datasets_only.py zoom_control_room_superset.zip zoom_control_room_datasets.zip
"""
import sys
import zipfile

import yaml

src, dst = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
    for item in zin.infolist():
        parts = item.filename.split("/")
        if len(parts) < 2:
            continue
        if parts[1] == "metadata.yaml":
            meta = yaml.safe_load(zin.read(item))
            meta["type"] = "SqlaTable"
            zout.writestr(item.filename, yaml.safe_dump(meta, sort_keys=False))
        elif parts[1] in ("databases", "datasets"):
            zout.writestr(item, zin.read(item))
print("wrote", dst)
