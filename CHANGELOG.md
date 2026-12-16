# Changelog

All notable changes to ZoomOps. Versions follow [semantic versioning](https://semver.org):

- **Patch** (1.0.**1**): fixes only, nothing to learn, safe to install any time.
- **Minor** (1.**1**.0): new features; existing behaviour keeps working. Usually needs `bench migrate`.
- **Major** (**2**.0.0): a change that needs action or changes how something works; the notes say what to do.

Each version is a Git tag (`v1.0.0`, …) in `github.com/sharif-basha/zoomops`. How to install or roll back a version: see **Versions and updating** in the README.

## [2.0.0] - 2026-12-16 - Google Meet and platform-neutral names

**Action needed when upgrading:** back up, then `migrate`. Records are renamed (data kept); update bookmarks, API clients, `clickhouse_sync` and the Superset datasets. See "Upgrading from 1.x to 2.0" in the README.

### Added
- **Google Meet**: a Meeting Account per Google Workspace domain (service account with domain-wide delegation, key stored encrypted). Users from the directory become Meeting Hosts; ZoomOps manages the Meet meetings of hosts you choose.
- Meetings created in ZoomOps become Google Calendar events with a Meet link; Calendar sends the **invitations** (new **Invitees** table with response status), changes and cancellations.
- Two-way sync with Google Calendar (title, time, description, invitees, recurrence), with the same three-way merge and conflict handling as Zoom; meetings created in Calendar are imported; deletions detected.
- Meet conference records become runs with attendance (participants, join/leave), running status in the Control Room, and **Import Past Meetings / Import Recordings** for Google accounts.
- Meet recordings (Drive) and transcripts (Google Docs, as text) as Meeting Recordings, copied to the NAS like Zoom recordings.
- **Platform** on accounts, meetings and hosts; platform-aware buttons (Check in Google, Cancel in Google, Join Meeting).
- `superset/datasets_only.py` to build dataset-only bundles; `ZOOMOPS_LEGACY_VIEWS=1` for pre-2.0 view names.

### Changed
- Records renamed: Online Meeting, Meeting Account, Meeting Host, Meeting Instance, Meeting Participant Session, Meeting Recording, Meeting Sync Conflict, Meeting Usage Daily, Meeting Webhook Event, Meeting API Log, Meeting Audit Trail, Webinar Panelist, Webinar Registrant. Field names unchanged.
- Number cards and charts renamed (Meetings Today, Webinars Today, Meetings Live Now, Meeting Sync Issues, Meetings Held, Meeting Minutes); the old ones are removed. Control Room page titled Meetings Control Room (same address).
- Superset generators read the renamed views; built zips are no longer stored in the repository.
- Error messages no longer assume Zoom.

## [1.1.0] - 2026-12-10 - NAS locations on recordings

### Added
- **NAS Location** on every saved Zoom Recording: Play / Download links through Frappe (everyone who can read the recording), and for ZoomOps Admins, Managers and System Managers the Windows network path, Windows folder, NAS folder path and a File Station link, each with a Copy button.
- **ZoomOps Settings → NAS Locations Shown on Recordings**: Windows Share Path, NAS Folder Path, File Station Link.
- **Stored As** column in the Zoom Recording list (Admins and Managers).

### Changed
- Zoom's links (Play URL, Share URL, Passcode, **Open in Zoom**) are shown only until the recording is saved on the NAS, then hidden.
- **Stored As** is visible to Admins and Managers only.
- Buttons renamed to **Play from NAS**, **Download from NAS**, **Retry Copy to NAS**.

### Documentation
- README restructured: purpose and scope, requirements, installation, configuration (every ZoomOps setting), usage, contributing, versioning, licence, support, security. Corrected the description of NAS downloads (one batch job).

## [1.0.0] - 2026-12-09

First complete release. Everything below, plus these fixes from a review of the whole sync:

### Fixed
- A Desk edit that Zoom rejected (status **Failed**) is no longer overwritten by the 15-minute sync or **Check in Zoom**.
- A meeting created in Desk can no longer be imported a second time if the sync runs while it is being created in Zoom.
- Background updates (running status, webinar registrant counts) no longer cause "Document has been modified after you opened it" for people editing a meeting.
- Past runs are always recorded as ended; they no longer show as running in the Control Room for up to 24 hours.
- Two jobs creating the same run no longer make the sync fail.

### Changed
- Changes made in Zoom to agenda and time zone are picked up every 15 minutes; every upcoming meeting is fully re-read from Zoom at least once a day (settings, passcode, recurrence).
- NAS downloads run as one batch job of about 3 minutes at a time, so syncs and attendance are not held up.
- Hosts and registrants are written only when something changed.
- Zoom API Log keeps every change and error but no longer every successful read (new setting **Log Successful Read Calls**). Old log rows are deleted in chunks.
- The app now reports its real version (1.0.0) in Frappe.

## [0.7.0] - 2026-12-08 - Recordings

### Added
- Cloud recordings pulled from Zoom by the 15-minute sync (last 2 days) and **Import Recordings…** on each Zoom Account (up to 365 days); linked to their meeting and run.
- Copy of every recording on a NAS storage folder (Synology share), size-checked, with **Play from Storage** / **Download from Storage** and the player on the form.
- Storage settings: folder, file types, **Check Storage Folder**, **Copy Existing Recordings**; a marker file stops writes when the share is not mounted.
- Audit trail entry for every play and download from storage.
- **Keep Storage Copies For (months)**: nightly removal of older NAS copies, each audited.

### Changed
- Zoom Recording shows topic, type, host, share link and passcode; share link and passcode are visible only to ZoomOps Admins and System Managers.
- Files Zoom offers no download for (AI summaries) are skipped.

## [0.6.0] - 2026-12-08 - Control Room in Desk

### Added
- **Zoom Control Room** page (`/app/zoom-control-room`): today's tiles, per-account timeline with live timers, running now, next 2 hours, run sheet (plan vs actual), issues, period charts, scorecards, participant log with CSV download. Live data with role permissions.
- **Connections** on Zoom Meeting (runs, recordings, attendees, registrants, conflicts, audit) and on Zoom Meeting Instance (attendees, recordings).

### Changed
- The Live Board is part of the Control Room; `/app/zoom-live-board` redirects there.

## [0.5.0] - 2026-12-08 - Webinar panelists

### Added
- **Import Panelists** from a pasted list, CSV or Excel; template download.
- Full invitation per panelist and **Copy Panelist Invitations**; panelist join links shown in full, wrapped in the table.
- Meetings converted to webinars in Zoom (and back) update the same record instead of creating a duplicate.

## [0.4.0] - 2026-12-08 - History, deletions, Superset Control Room

### Added
- **Import Past Meetings** from Zoom's history (up to 180 days).
- Meetings and webinars deleted in Zoom are marked **Deleted Remotely** (sync, webhooks, **Check in Zoom**).
- "Running now" status and today's finished runs without webhooks.
- Superset **Zoom Control Room** dashboard bundle.

### Fixed
- Superset Control Room charts on newer ClickHouse (Int64/Float64 mixes).

## [0.3.0] - 2026-12-08 - Superset dashboards

### Added
- Superset bundles for ClickHouse (`clickhouse_sync`): **Zoom Analytics** and **Zoom Schedule** (needs only `v_zoom_meeting`); generator binds to an existing Superset database connection.

## [0.2.0] - 2026-12-04 - Webinars in Zoom Meeting

### Added
- Zoom Live Board page.

### Changed
- Webinars merged into **Zoom Meeting** with a **Type** field (Meeting / Webinar); a patch moves existing webinars.

## [0.1.0] - 2026-12-04 - First build

### Added
- Multi-account Zoom management for Frappe: Zoom Accounts (Server-to-Server OAuth), hosts, meetings and webinars created in Desk and synced both ways, webhooks, conflict handling, attendance and daily usage, five reports, roles, hash-chained audit trail, ZoomOps workspace.

### Fixed
- Time zones on servers without a time zone database (pytz fallback).

[1.0.0]: https://github.com/sharif-basha/zoomops/compare/v0.7.0...v1.0.0
[0.7.0]: https://github.com/sharif-basha/zoomops/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/sharif-basha/zoomops/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/sharif-basha/zoomops/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/sharif-basha/zoomops/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/sharif-basha/zoomops/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/sharif-basha/zoomops/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/sharif-basha/zoomops/releases/tag/v0.1.0
