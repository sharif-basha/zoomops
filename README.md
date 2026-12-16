# ZoomOps for Frappe

**Version 2.0.0** · Frappe v15 · MIT licence · [Changelog](CHANGELOG.md)

> ZoomOps manages online meetings across several Zoom accounts and Google Workspace domains (Google Meet) from one place in Frappe Desk. It schedules them, syncs changes both ways, tracks attendance, keeps recordings (optionally on your own NAS), and records every change in a tamper-evident audit trail.

## Table of contents

- [Purpose and scope](#purpose-and-scope)
- [Features](#features)
- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration](#configuration)
- [Usage](#usage)
- [Contributing](#contributing)
- [Versioning and changelog](#versioning-and-changelog)
- [License](#license)
- [Support](#support)
- [Security](#security)
- [Acknowledgements](#acknowledgements)
- [Maintainers](#maintainers)

---

## Purpose and scope

**Problem.** An organisation with many separate Zoom accounts (here about 10, each with its own licensed hosts) and Google Meet in one or more Google Workspace domains has no single view of what is scheduled, what is running, who attended, and where the recordings are. People log in to each account separately, double-book hosts and lose track of changes.

**Approach.** ZoomOps connects each Zoom account with its own Server-to-Server OAuth app, and each Google Workspace domain with a service account that has domain-wide delegation. Meetings and webinars become Frappe records that sync both ways with Zoom: by webhooks when the server is reachable from the internet, and by a 15-minute sync otherwise. Attendance, recordings and every change are stored in Frappe, so they can be reported on, permissioned and audited like any other business data.

**In scope**

- Several Zoom accounts and Google Workspace domains in one Frappe site, each with its own credentials and admins
- Google Meet meetings as Google Calendar events with invitations, synced both ways, with attendance, recordings and transcripts
- Meetings and webinars: create, edit, cancel, panelists, registrants, invitations
- Two-way sync with conflict detection, deletion and meeting-to-webinar conversion handling
- Attendance per run, daily usage, reports, a live Control Room and optional Superset dashboards
- Cloud recordings in Frappe, with an optional copy on a NAS (e.g. Synology) and playback from there
- Roles, record-level permissions and a hash-chained audit trail

**Out of scope**

- Zoom Phone, Zoom Rooms, chat and whiteboards; webinars on Google Meet (Google Meet has none)
- Microsoft Teams and Webex (planned as later versions)
- Changing Zoom account settings, users or licences (do that in Zoom)
- Recordings saved on a host's own computer (Zoom's API cannot reach them)
- Deleting anything in Zoom other than meetings and webinars you cancel from Desk

**Project status:** active development, used in production on Frappe v15.

## Features

| Area | What you get |
| --- | --- |
| Platforms | **Zoom** and **Google Meet**, side by side: one meeting list, calendar, Control Room, attendance, recordings and audit trail for both |
| Accounts | One **Meeting Account** per Zoom account or Google Workspace domain. Encrypted secrets, cached tokens with a refresh lock, **Test Connection**, **Sync Now** |
| Meetings | Create, edit and cancel from Desk (scheduled, recurring, instant). Double-booking check per host. **Find Free Account** across all accounts. Start, join link, invitation copy |
| One form for both | **Online Meeting** holds meetings *and* webinars: choose **Type** at the top and only the matching fields show. One list, one calendar, one Control Room |
| Webinars | One-off and recurring webinars. Panelists (bulk import, personal join links, full invitations). Registration with bulk **Approve / Deny**, **Add Registrant**, registered-vs-attended |
| Sync | Webhooks when reachable; otherwise a 15-minute sync that also picks up running sessions, finished runs, deletions and conversions. Three-way merge with conflict records you resolve side by side |
| Attendance | Join/leave per person, replaced by Zoom's participant report after each run. Unique attendees, peak, minutes, attendance %, late joiners, daily usage |
| Recordings | Cloud recordings linked to their meeting and run; optional NAS copy with playback, access audit and retention |
| Control Room | Live operations page: today's tiles, per-account timeline with timers, run sheet (plan vs actual), issues, charts, scorecards, participant log |
| Reports | Account Usage Summary, Meeting Attendance Detail, Webinar Attendance, Host Activity, Sync Health |
| Superset | Optional dashboard bundles for ClickHouse (via `clickhouse_sync`): Zoom Analytics, Zoom Schedule, Zoom Control Room. See `superset/README.md` |
| Security and audit | Roles (Admin, Manager, User, Auditor), record-level rules, HMAC-verified webhooks, Meeting API Log, insert-only hash-chained Meeting Audit Trail verified nightly |

## Requirements

| Requirement | Version | Notes |
| --- | --- | --- |
| Frappe Framework | v15 | Tested on v15 alongside ERPNext and HRMS; v16 is targeted but not yet verified |
| Python | 3.10+ | The bench's Python |
| OS | Ubuntu / Debian Linux, or WSL 2 on Windows | Production: a Linux server with supervisor |
| Background workers and scheduler | Running | `bench start` in development; supervisor (or systemd) in production |
| Google Workspace | A Google Cloud service account authorised for domain-wide delegation in each domain's Admin console | Needs a Workspace super admin. Meet recordings and transcripts depend on your Workspace edition |
| Zoom | One Server-to-Server OAuth app per Zoom account | Created by the account owner or an admin. Attendance reports and cloud recordings need a paid Zoom plan; webinars need the Webinars add-on |
| Public HTTPS address | Optional | Only for webhooks (near real time). Without it, the 15-minute sync is used |
| ClickHouse + Superset | Optional | Only for the Superset dashboards (`clickhouse_sync` app) |
| NAS share (NFS or SMB) | Optional | Only for storing recording files; Synology steps are below |

## Installation

### 1. Get the app

**From GitHub (recommended).** The repository is private, so Git asks for your GitHub user name and a personal access token.

```bash
cd ~/frappe-bench
bench get-app https://github.com/sharif-basha/zoomops --branch main
bench --site mysite.local install-app zoomops
bench --site mysite.local enable-scheduler
bench --site mysite.local clear-cache
```

To run a specific release instead of the latest code, see [Versioning and changelog](#versioning-and-changelog).

**From a zip on WSL.** Copy and unzip from the **WSL terminal**, not Windows Explorer (keeps permissions correct, avoids `Zone.Identifier` files). Keep the bench under your Linux home folder, never under `/mnt/c/...`.

```bash
ls /mnt/c/Users/                                   # find your Windows user name
cp /mnt/c/Users/<YourWindowsUser>/Downloads/zoomops.zip ~/
unzip -o ~/zoomops.zip -d ~/frappe-bench/apps/     # sudo apt-get install -y unzip, if missing
cd ~/frappe-bench
cd apps/zoomops && git init -q && git add -A && git commit -qm "ZoomOps" && cd ../..
./env/bin/pip install -e apps/zoomops
grep -qx "zoomops" sites/apps.txt || { sed -i -e '$a\' sites/apps.txt; echo "zoomops" >> sites/apps.txt; }
bench --site mysite.local install-app zoomops
bench --site mysite.local enable-scheduler
bench --site mysite.local clear-cache
```

Replace `mysite.local` with your site name throughout.

### 2. Restart and verify

- Development: `bench start` (also runs workers and the scheduler)
- Production: `sudo supervisorctl restart all`. Without sudo: `kill -TERM $(pgrep -o -f "gunicorn.*frappe.app"); pkill -f "frappe worker"; pkill -f "frappe schedule"`

Open Desk: a **ZoomOps** workspace appears in the sidebar, and **Help → About** lists ZoomOps with its version. Check from the shell:

```bash
cd ~/frappe-bench/apps/zoomops && git describe --tags --always
```

### 3. Prepare each Zoom account (repeat for every account)

Sign in to [marketplace.zoom.us](https://marketplace.zoom.us) as that account's **owner or an admin** allowed to create Server-to-Server OAuth apps.

1. **Develop → Build App → Server-to-Server OAuth App**, named `ZoomOps`.
2. On **App Credentials**, copy the **Account ID**, **Client ID** and **Client Secret**.
3. On **Information**, fill in the required company and contact fields.
4. On **Scopes**, add these (always the `:admin` variant, never `:master`):

   | Area | Scopes |
   | --- | --- |
   | Users | `user:read:list_users:admin`, `user:read:user:admin` |
   | Meetings | `meeting:read:list_meetings:admin`, `meeting:read:meeting:admin`, `meeting:write:meeting:admin`, `meeting:update:meeting:admin`, `meeting:delete:meeting:admin`, `meeting:read:invitation:admin` |
   | Past meetings | `meeting:read:past_meeting:admin`, `meeting:read:list_past_instances:admin`, `meeting:read:list_past_participants:admin` |
   | Webinars | `webinar:read:list_webinars:admin`, `webinar:read:webinar:admin`, `webinar:write:webinar:admin`, `webinar:update:webinar:admin`, `webinar:delete:webinar:admin` |
   | Webinar panelists | `webinar:read:list_panelists:admin`, `webinar:write:panelist:admin`, `webinar:delete:panelist:admin` |
   | Webinar registrants | `webinar:read:list_registrants:admin`, `webinar:write:registrant:admin`, `webinar:update:registrant_status:admin` |
   | Past webinars | `webinar:read:list_past_instances:admin`, `webinar:read:list_past_participants:admin` |
   | Reports | `report:read:list_meeting_participants:admin`, `report:read:list_webinar_participants:admin`, `report:read:webinar:admin` |
   | Recordings | `cloud_recording:read:list_user_recordings:admin`; to copy files to a NAS also `cloud_recording:read:recording:admin` and `cloud_recording:read:list_recording_files:admin` |

   If Zoom later says *"does not contain scopes: [...]"*, add exactly the scope it names. Older apps with classic scopes need `meeting:read:admin`, `meeting:write:admin`, `webinar:read:admin`, `webinar:write:admin`, `user:read:admin`, `report:read:admin`, `recording:read:admin`.
5. Optional (webhooks): on **Feature**, turn on **Event Subscriptions**, click **Add Event Subscription** and copy the **Secret Token**. Keep the page open for step 4.
6. **Activate** the app.

### 4. Connect the accounts in ZoomOps

1. **Meeting Account → New**: enter an Account Name (e.g. `Sales-1`), a calendar colour, the **Account ID**, **Client ID**, **Client Secret** and (optional) **Webhook Secret Token**. Add yourself and other owners under **Account Admins**. Save.
2. Click **Test Connection**. It imports the account's users as **Meeting Hosts** and shows the granted scopes.
3. **Actions → Sync Now** imports upcoming meetings and webinars. **Actions → Import Past Meetings…** and **Actions → Import Recordings…** bring in history (see [Usage](#usage)).
4. Webhooks (optional): copy the **Webhook Endpoint URL** (Actions → Copy Webhook URL), paste it in Zoom as the **Event notification endpoint URL**, click **Validate**, and add the events:
   - Meeting: created, updated, deleted, started, ended, participant joined, participant left, converted to webinar
   - Webinar: created, updated, deleted, started, ended, participant joined, participant left, converted to meeting, registration created, approved, denied, cancelled
   - Recording: all recordings have completed
   - User: created, updated

#### Webhooks need a public HTTPS address

Zoom must reach your site over the internet. Without that, everything still works through the 15-minute sync, only less immediately. To try webhooks from WSL, use a tunnel such as Cloudflare's quick tunnel:

```bash
curl -L https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb -o cloudflared.deb
sudo dpkg -i cloudflared.deb
cloudflared tunnel --url http://localhost:8000
bench use mysite.local
bench --site mysite.local set-config host_name https://<your-tunnel>.trycloudflare.com
```

Re-save each Meeting Account so its Webhook Endpoint URL uses the tunnel address, and paste that into Zoom. Quick-tunnel addresses change on every restart; production needs a fixed domain with HTTPS.

### 4b. Connect a Google Workspace domain (Google Meet)

One **Meeting Account** per Workspace domain. You need a Google Cloud project and a Workspace **super admin**.

1. **Google Cloud console** ([console.cloud.google.com](https://console.cloud.google.com)), in a project of your organisation: **APIs & Services → Enable APIs** and enable **Admin SDK API**, **Google Calendar API**, **Google Meet REST API** and **Google Drive API**.
2. **IAM & Admin → Service Accounts → Create service account** (e.g. `zoomops`). No project roles are needed. Open it → **Keys → Add key → Create new key → JSON** and download the file. Keep it safe: it is the account's password.
3. Note the service account's **Unique ID** (a long number; ZoomOps also shows it as *Client ID for Domain-wide Delegation* after saving).
4. **Workspace Admin console** ([admin.google.com](https://admin.google.com)) of the domain: **Security → Access and data control → API controls → Manage Domain Wide Delegation → Add new**. Client ID = the Unique ID; OAuth scopes (comma-separated):

   ```text
   https://www.googleapis.com/auth/admin.directory.user.readonly,https://www.googleapis.com/auth/calendar.events,https://www.googleapis.com/auth/meetings.space.readonly,https://www.googleapis.com/auth/drive.readonly
   ```

   For several domains, repeat this step in each domain's Admin console (the same service account can be authorised in each), or use one service account per domain.
5. In ZoomOps: **Meeting Account → New**, **Platform = Google Meet**, Account Name (e.g. `Meet-example.com`), **Workspace Domain** (`example.com`), **Admin User Email** (an admin of that domain, used only to read the user directory), paste the whole key file into **Service Account Key (JSON)**, add Account Admins, **Save**. The key is stored encrypted and the field is emptied.
6. **Test Connection**: imports the domain's users as **Meeting Hosts** and checks Calendar, Meet and Drive access; any scope that is missing is named.
7. On the **Meeting Hosts** whose Meet meetings ZoomOps should manage, tick **Manage This User's Meetings** (or just create a meeting for them in ZoomOps: that ticks it). Only those users' calendars and Meet records are read.

Delegation changes in the Admin console can take a while to apply; if Test Connection reports a refused scope just after setup, try again later.

### 5. Give people access

Assign roles in **User → Roles**:

| Role | Can do |
| --- | --- |
| ZoomOps Admin | Everything: accounts, settings, all meetings, logs, recording share links and passcodes |
| ZoomOps Manager | All meetings, recordings and analytics. Narrow to some accounts with a **User Permission** on `Meeting Account` |
| ZoomOps User | Create meetings; see and edit only meetings they own, host (Meeting Host → Frappe User), or whose account they administer |
| ZoomOps Auditor | Read-only, including Audit Trail and API Log |

Zoom hosts are matched to Frappe users by email automatically (**Meeting Host → Frappe User**).

### Uninstall

```bash
bench --site mysite.local uninstall-app zoomops
```

This removes ZoomOps' DocTypes and data from the site. Recording files on a NAS are not touched. Take a backup first: `bench --site mysite.local backup --with-files`.

## Configuration

Credentials are stored per **Meeting Account** (encrypted). Everything else is in **ZoomOps Settings**:

| Setting | Default | What it controls |
| --- | --- | --- |
| Default Meeting Time Zone | system time zone | IANA name for new meetings, e.g. `Asia/Kolkata` |
| Internal Email Domains | (none) | One per line; matching participants count as internal |
| Auto-merge Non-conflicting Edits | on | When both Desk and Zoom changed a meeting, merge edits to different fields automatically |
| Allow Overlapping Meetings for a Host | off | Switches off the double-booking check |
| Finalize Attendance After (minutes) | 15 | Wait after a run ends before fetching Zoom's participant report |
| Nightly Backfill Window (days) | 2 | How far back the nightly job looks for missed runs |
| API Log Retention (days) | 90 | Older Meeting API Log rows are deleted nightly |
| Log Successful Read Calls | off | Off: the API log keeps changes and errors only. Turn on briefly when troubleshooting |
| Webhook Event Retention (days) | 30 | Older webhook events are deleted nightly |
| Participant Data Retention (days) | 0 (forever) | Older attendance rows are deleted nightly |
| Copy Recordings to Storage Folder | off | Download recording files to the folder below |
| Storage Folder | `/mnt/zoom-recordings` | Absolute path of the mounted NAS share |
| Video / Audio / Transcripts / Chat / Other | on / on / on / on / off | Which recording file types are copied |
| Keep Storage Copies For (months) | 0 (forever) | Older NAS copies are deleted nightly (records and Zoom's copy stay) |
| Windows Share Path / NAS Folder Path / File Station Link | (blank) | How a saved recording's NAS location is shown to Admins and Managers; blank hides that location |

Never put Zoom secrets or NAS passwords in files under version control. Zoom secrets belong in the Meeting Account form; a NAS password (SMB only) in a root-only file on the server.

## Usage

### Quick start: your first meeting

1. **ZoomOps → New Meeting**. Pick an account and host, or set the time first and click **Find Free Account** to see which accounts have a free licensed host.
2. Save. **Sync Status** shows **Pending** and turns **Synced** within seconds, when a worker has created it in Zoom.
3. The form now shows the Zoom meeting ID, join link and **Copy Invitation**. Open the **Control Room** to see it on today's timeline.

### Day-to-day

- **Edit:** change the form and save. Changes made in Zoom flow back by webhook or the 15-minute sync; every upcoming meeting is also fully re-read from Zoom once a day.
- **Conflicts:** if the same field changed in both Desk and Zoom, the meeting shows **Conflict**. Click **Resolve Conflict**, compare, and choose **Keep Desk Version** or **Keep Zoom Version**.
- **Failed:** Zoom rejected a Desk change (see **Last Sync Error**). The sync leaves it alone so your change is not overwritten; fix the field and save again.
- **Cancel:** **Actions → Cancel in Zoom**. The record stays for audit and analytics.
- **Check in Zoom:** fetches the meeting from Zoom now and applies changes (time, topic, conversion, deletion) without waiting for the sync.
- **Connections:** the bottom of each meeting lists its runs, recordings, attendees, registrants, conflicts and audit entries, with counts. Each run lists its attendees and recordings.
- **Attendance:** open a **Meeting Instance** (a run) for the attendance chart and attendee table, or use the **Meeting Attendance Detail** report.
- **Lists:** the Online Meeting list has **Show → Meetings / Webinars / Both** and a **Type** column; the calendar has a **Type** filter and a colour per account.

### Webinars

Set **Type** to **Webinar** (or use **New Webinar**): the form shows Registration, Panelists and webinar settings. Type is locked once the session exists in Zoom. Hosts need the Zoom Webinars add-on: tick **Has Webinar Licence** on the **Meeting Host** (it is ticked automatically once a host has any webinar). For webinars, Host and **Find Free Account** offer licensed webinar hosts only.

- **Panelists:** add rows (name, email), or **Panelists → Import Panelists…** to paste a list or upload CSV / Excel (*Name*, *Email*; add to or replace the list; invalid rows listed, duplicates skipped). **Download Template** gives a sample. Saving sends them to Zoom in batches of 30.
- **Invitations:** after sync, each panelist row shows its full personal join link and a **Full Invitation**. **Copy Panelist Invitations** copies all of them, ready for email or WhatsApp.
- **Registrants:** **Registrants → View Registrants**; tick people and use **Actions → Approve in Zoom / Deny in Zoom**. **Add Registrant** registers someone manually.
- **After the webinar:** registrants show **Attended** and minutes; the **Webinar Attendance** report shows approved vs attended and the no-show rate.
- **Converted in Zoom:** if a meeting is converted to a webinar (or back) and keeps its ID, the same record switches Type and follows Zoom; past runs stay linked and the change is audited.

### Google Meet meetings

Choose a Google Meet account and a host, set the time, add **Invitees** (email, optional name, optional attendee) and save. ZoomOps creates a Google Calendar event in the host's calendar with a Meet link, and **Google Calendar emails the invitations** (and later changes and cancellations). The form then shows the **Meet Code**, the join link and each invitee's response.

- **Edits** in ZoomOps update the calendar event; edits in Google Calendar (title, time, description, invitees, recurrence) come back with the 15-minute sync. A field changed on both sides becomes a **Conflict** as with Zoom.
- **Recurring:** Daily, Weekly (weekdays) or Monthly (day of month), ending after N occurrences or on a date. Google Meet has no instant or "no fixed time" meetings and no webinars.
- **Meetings created directly in Google Calendar** by a managed host (with a Meet link) are imported. Calls started without a calendar event (e.g. `meet.new`) appear as past records named *Google Meet &lt;code&gt;*.
- **Runs and attendance:** each Meet conference becomes a **Meeting Instance**; after it ends, ZoomOps reads the participants and their join/leave times. Names are always available; emails only for people in your connected Workspace domains (Google returns user IDs, which ZoomOps matches to Meeting Hosts).
- **Running now:** a Meet call in progress shows as running in the Control Room (up to 15 minutes behind).
- **Recordings and transcripts:** Meet saves them to the organiser's Google Drive; ZoomOps lists them as **Meeting Recordings** (MP4 and transcript as text) and copies them to the NAS like Zoom recordings. Recording must be switched on in the meeting, and is available on Workspace editions that include Meet recording.
- **Cancel in Google** removes the event from the host's calendar and Google emails the invitees.
- **Find Free Account** offers Google users that have *Manage This User's Meetings* ticked.

### Meetings Control Room

**ZoomOps → Control Room** (`/app/zoom-control-room`) is the page for watching all accounts. It reads live Frappe data, refreshes every 30 seconds, and shows each user only what their role allows. `/app/zoom-live-board` redirects here.

- **Filters:** Meeting Account, Type, Host, period (default: last 7 days).
- **Today and right now:** planned, running, completed, not held / overdue, people, hours delivered, accounts busy, still to come.
- **Today by account:** a timeline per account with a "now" line, live timers and Join links for running sessions, countdowns to the next one, and sync or connection warnings.
- **Running now** and **Starting in the next 2 hours**.
- **Today's run sheet:** planned vs actual. Red when more than 10 minutes late or attendance is under 50%; amber when overrunning by more than 10 minutes.
- **Needs attention:** not held, should be running, late start, overran, no attendees, low attendance, sync problem.
- **Selected period:** outcomes per day, hours planned vs delivered, time stayed, internal vs external, joining behaviour, plan vs actual, account and host scorecards, participant log (latest 500 on screen; CSV download from the menu).

Without webhooks, "running now" and attendance are up to 15 minutes behind Zoom, and attendee lists arrive after a run ends.

### Importing history

- **Past meetings:** **Meeting Account → Actions → Import Past Meetings…** (30, 90 or 180 days; Zoom keeps report data about 6 months). Each past run becomes a Meeting Instance; attendee lists follow within minutes. Meetings that no longer exist in Zoom are created as read-only **Completed** (*Past*) records. Uses Zoom's usage report (paid plan); otherwise falls back to what Zoom still lists as previous meetings.
- **Recordings:** **Meeting Account → Actions → Import Recordings…** (30, 90, 180 or 365 days).
- The result of both appears in the account's **Last Sync Result**.

### Deleted or cancelled in Zoom

A meeting or webinar deleted in Zoom is marked **Deleted Remotely**: kept for audit and analytics, and read-only. It is detected by webhook, by the 15-minute sync, or immediately with **Check in Zoom**, and recorded in **Meeting Audit Trail**.

### Recordings

Cloud recordings appear as **Meeting Recording** records linked to their meeting and run, visible in each one's **Connections** and in the Meeting Recording list.

- Every 15-minute sync pulls the last 2 days of recordings for every host; files still *processing* in Zoom are updated when ready. With webhooks, `recording.completed` adds them at once.
- Each record has topic, host, type, start and end, file type and size and status. Until the recording is saved on the NAS, the form also shows **Zoom Cloud Links**: the **Zoom Play URL** (and, for ZoomOps Admins and System Managers, the **Share URL** and **Passcode**) and an **Open in Zoom** button. Once the NAS copy is saved, the Zoom links are hidden and the **NAS Location** is shown instead.
- Recordings in Zoom's trash are skipped. If the recordings scope is missing, the sync still runs and **Last Sync Result** names the scope.

### Storing recordings on a NAS (Synology)

ZoomOps can copy finished recordings (video, audio, transcripts and captions, chat) to a NAS share and play them from there. Zoom keeps its copy; ZoomOps never deletes anything in Zoom.

**On the Synology (DSM)**

1. **Control Panel → Shared Folder → Create** `zoom-recordings`.
2. **Control Panel → File Services → NFS:** enable NFS (NFSv3 is enough; NFSv4.1 if you prefer).
3. **Shared Folder → zoom-recordings → Edit → NFS Permissions → Create:** Hostname or IP = the Frappe server's IP; Privilege **Read/Write**; Squash **Map all users to admin**; Security **sys**; tick **Allow connections from non-privileged ports**. Note the **Mount path** (e.g. `/volume1/zoom-recordings`).

**On the Frappe server** (needs sudo; replace `NAS_IP` with the NAS address):

```bash
sudo apt install -y nfs-common
sudo mkdir -p /mnt/zoom-recordings
showmount -e NAS_IP                                    # should list the share and this server
sudo mount -t nfs -o vers=3 NAS_IP:/volume1/zoom-recordings /mnt/zoom-recordings
df -h /mnt/zoom-recordings                             # shows the NAS size, not the server disk
sudo -u frappe touch /mnt/zoom-recordings/test && sudo -u frappe rm /mnt/zoom-recordings/test && echo writable
echo 'NAS_IP:/volume1/zoom-recordings /mnt/zoom-recordings nfs vers=3,_netdev,nofail 0 0' | sudo tee -a /etc/fstab
sudo systemctl daemon-reload
```

Run the write test as the user that runs Frappe (`ps -o user= -p $(pgrep -o -f "gunicorn.*frappe.app")`). On **WSL**, add `[boot]` / `command = mount -a` to `/etc/wsl.conf` and run `wsl --shutdown` from PowerShell. If NFS will not connect, mount over SMB with `cifs-utils` and a root-only credentials file (type the password into it on the server yourself).

**In ZoomOps**

1. Add the two extra recording scopes (see the scope table) to each Zoom app.
2. **ZoomOps Settings → Recording Storage (NAS):** tick **Copy Recordings to Storage Folder**, set the folder, choose file types, **Save**.
3. **Recording Storage → Check Storage Folder:** confirms the server can write there, shows free space and writes a marker file `.zoomops-storage` (do not delete it).
4. **Recording Storage → Copy Existing Recordings** queues recordings already in ZoomOps.

Turn storage on in **one** Frappe site only.

**How it works**

- Every 5 minutes one batch job downloads pending files for about 3 minutes, newest first, so syncs and attendance are not held up. Files still *processing* in Zoom wait.
- Files are saved as `Account/YYYY/MM/YYYY-MM-DD HHMM Topic/<type>_<id>.<ext>` under a temporary name, checked against Zoom's size, then renamed. Failures are retried up to 5 times, then shown as **Failed** with **Retry Copy to NAS**.
- If the share is not mounted, the marker is missing and nothing is written, so the server's own disk never fills. The reason shows in **Storage Folder Check**.
- Files Zoom offers no download for (such as AI summaries) are marked **Not Selected**.
- A recording's **Storage Copy** shows Pending, Downloading, Saved, Failed, Not Selected or Removed. Saved video and audio play on the form; **Play from NAS** and **Download from NAS** stream from the NAS with the record's permissions.
- **NAS Location** on a saved recording, each with a **Copy** button:
  - **Play / Download (browser):** links through Frappe, for everyone who can read the recording; permission-checked and audited.
  - **Windows network path** and **Windows folder** (e.g. `\\192.168.32.18\zoom-recordings\Info\2026\12\…`), **NAS folder path** (e.g. `/volume1/zoom-recordings/Info/…`) and **Open folder in File Station**: shown to ZoomOps Admins, Managers and System Managers only, together with **Stored As** (also a column in the recordings list). They need the person's own NAS login with access to `zoom-recordings`; access there is not checked or audited by ZoomOps. Browsers cannot open a Windows path, so paste it into File Explorer.
  - Set them up in **ZoomOps Settings → NAS Locations Shown on Recordings**: **Windows Share Path** (e.g. `\\192.168.32.18\zoom-recordings`), **NAS Folder Path** (e.g. `/volume1/zoom-recordings`) and **File Station Link** (the DSM address with `{folder}` where the folder goes, e.g. `http://192.168.32.18:5007/?launchApp=SYNO.SDS.App.FileStation3.Instance&launchParam=openfile%3D{folder}`). Synology does not document a folder-link format; if yours does not open the folder, enter the plain DSM address. Leave a field blank to hide that location. Windows paths need SMB enabled on the Synology for those users.
- Every play and download is written to **Meeting Audit Trail** (one entry per person, recording and action per 30 minutes).
- **Keep Storage Copies For (months)** deletes older NAS copies nightly and audits each deletion. Files deleted over NFS skip the Synology recycle bin; use snapshots as the safety net.

### Scheduled jobs

| When | Job |
| --- | --- |
| Every 5 min | Retry pending pushes; finalize attendance for ended runs; retry stuck webhooks; NAS download batch |
| Every 15 min | Per enabled account: hosts, upcoming meetings and webinars (fully re-read daily), deletions, running status, today's finished runs, last 2 days of recordings, registrants |
| 01:15 daily | Backfill missed runs (Nightly Backfill Window) |
| 02:30 daily | Daily usage rollups |
| 03:00 daily | NAS retention; log retention; audit chain verification |

### Troubleshooting

| Symptom | Likely cause and fix |
| --- | --- |
| Meeting stays **Pending** | Workers not running (`bench start` or supervisor). See the meeting's **Last Sync Error**, then **Meeting API Log** |
| Meeting shows **Failed** | Zoom rejected the change; fix the field named in **Last Sync Error** and save again |
| "does not contain scopes: [...]" | Add exactly that scope to the account's Zoom app, then **Test Connection** |
| Test Connection: credentials rejected | Re-copy Account ID, Client ID and Secret; make sure the Zoom app is **activated** |
| Zoom: "URL validation failed" | Webhook Secret Token must match Zoom's, the account must be saved, the URL must be public HTTPS |
| `invalid signature` in Zoom's webhook logs | The secret token was regenerated in Zoom; paste the new one into the Meeting Account |
| No attendance after a meeting | Basic (free) Zoom accounts have no participant report; with webhooks, live data is used |
| Nothing runs on schedule | `bench --site mysite.local enable-scheduler`; check **Scheduled Job Log** |
| `ModuleNotFoundError: No module named 'zoomops'` or old code after an update | Restart: the web server keeps old code in memory (see [Restart and verify](#2-restart-and-verify)) |
| `No module named 'zoneinfo'` / time zone errors | `./env/bin/pip install tzdata` in the bench folder, then restart |
| Control Room empty or out of date | Check the account's **Last Sync Result** and that the scheduler runs; press **Refresh** |
| Recording **Storage Copy** stays Pending | NAS not mounted or not prepared (see **Storage Folder Check**), or workers not running |
| Recording copy **Failed**: "Zoom refused the download" | Add the scope Zoom names in **Last Download Error**, then **Retry Copy to NAS** |
| `mount.nfs: access denied` / `Protocol not supported` | NFS rule missing this server's IP / use `vers=3` or enable NFSv4.1 in DSM |
| Need every Zoom call in the API log | Tick **Log Successful Read Calls** while troubleshooting |
| Google: "Google refused a token … with scope …" | Domain-wide delegation for the service account's Client ID is missing that scope, or the user is not in the domain. Add the scope in the Admin console (step 4b) and wait a little |
| Google: Test Connection lists users but no meetings appear | Tick **Manage This User's Meetings** on the hosts; only meetings they organise (with a Meet link) are imported |
| Google: attendee has a name but no email | People outside your connected Workspace domains: Google gives ZoomOps no email for them |
| Anything else | Desk → **Error Log**; **Meeting Webhook Event** list (Failed events have **Retry**) |

## Contributing

ZoomOps is maintained in a private repository. Changes from colleagues are welcome as issues and pull requests.

### Reporting a bug

1. Search the [issues](https://github.com/sharif-basha/zoomops/issues), including closed ones.
2. Open a new issue with:
   - what you did (steps, the meeting or account involved, by name, not credentials),
   - what you expected and what happened (full error text from **Error Log**, **Last Sync Error** or **Meeting API Log**),
   - the ZoomOps version (`git describe --tags`), Frappe version (`bench version`) and site.
3. Remove secrets, tokens, passcodes and participants' personal data from logs and screenshots.

Security problems: see [Security](#security), not a public issue.

### Suggesting a feature

Describe the problem you want solved and who it affects before proposing a solution. Larger changes are agreed in the issue before work starts.

### Submitting changes

1. Branch from `main`: `fix/<short-description>` or `feature/<short-description>`.
2. Develop on a development bench with developer mode on (`bench set-config -g developer_mode 1`), so DocType changes made in Desk are written to the app's JSON files.
3. Keep each pull request to one change. Update `CHANGELOG.md` under a new version heading and, where behaviour changes, this README.
4. Check before pushing:
   ```bash
   python -m compileall -q zoomops                       # Python syntax
   node --check zoomops/zoomops/doctype/<doctype>/<doctype>.js
   bench --site <dev-site> migrate                       # DocType and patch changes apply cleanly
   ```
   There is no automated test suite yet; describe in the pull request how you tested (which Zoom account, which steps).
5. Write commit messages that say what changed and why, in plain words (first line under 72 characters).
6. Open a pull request against `main`, linking the issue (`Closes #<number>`). The maintainer reviews, then merges and tags a release.

### Code conventions

- All calls to Zoom go through `zoom_client.ZoomClient`, which handles tokens, retries and logging.
- Background writes that people do not make themselves use `update_modified=False`, so editors are not interrupted.
- New data migrations go in `zoomops/patches/` and are listed in `patches.txt`.
- Never log or store secrets in plain text; use Password fields and `redact()`.

### Project structure

```text
zoomops/
├── CHANGELOG.md, README.md, license.txt, pyproject.toml
├── superset/                 # Superset import bundles and generators (see superset/README.md)
└── zoomops/
    ├── hooks.py              # scheduler, permission hooks, install hooks
    ├── auth.py               # Server-to-Server OAuth tokens with a Redis lock
    ├── zoom_client.py        # the only code that calls Zoom; logs calls
    ├── meetings.py           # push to Zoom, apply from Zoom, three-way merge
    ├── sync.py               # 15-minute reconcile, backfill, history import
    ├── webhooks.py           # verified webhook inbox and handlers
    ├── webinars.py           # panelists and registrants
    ├── google_meet.py        # Google Meet connector: Directory, Calendar, Meet, Drive
    ├── legacy.py             # pre-2.0 record names (rename migration, audit chain)
    ├── recordings.py         # cloud recordings: 15-minute pull, Import Recordings
    ├── archive.py            # NAS copies: download batch, play/download, retention
    ├── analytics.py          # attendance metrics, finalize, daily rollup
    ├── control_room.py       # Control Room data; live_board.py: today's timeline
    ├── controllers.py        # validation for Online Meeting
    ├── permissions.py        # record-level rules for ZoomOps User
    ├── audit.py              # hash-chained audit trail
    ├── api.py                # whitelisted methods used by Desk buttons
    ├── tasks.py              # scheduler entry points
    ├── install.py, setup_desk.py
    ├── patches/              # data migrations
    └── zoomops/              # module: 16 DocTypes, 5 reports, Zoom Control Room page
```

## Versioning and changelog

ZoomOps follows [Semantic Versioning](https://semver.org): **1.0.x** fixes only; **1.x.0** new features (usually needs `migrate`); **2.0.0** something you must act on, explained in the changelog. Every version is a Git tag (`v1.0.0`, …) and is described in [CHANGELOG.md](CHANGELOG.md).

**See what a server runs:** `cd ~/frappe-bench/apps/zoomops && git describe --tags --always`. `v1.0.0` is exactly that release; `v1.0.0-3-gabc1234` is 3 commits after it.

**Install a version (recommended):**

```bash
cd ~/frappe-bench/apps/zoomops
git fetch --tags origin
git checkout v1.0.0                      # the version you want from CHANGELOG.md
cd ~/frappe-bench
bench --site mysite.local migrate
bench --site mysite.local clear-cache
sudo supervisorctl restart all           # or the no-sudo restart above
```

Then hard-refresh the browser (Ctrl+Shift+R). Git reports "detached HEAD" after checking out a tag; that is normal.

**Roll back:** the same commands with the previous tag. Database changes are not undone (new fields stay unused; data written meanwhile is kept). Back up before a major version: `bench --site mysite.local backup --with-files`.

**Upgrading from 1.x to 2.0** (records get platform-neutral names; all data is kept):

1. Back up first: `bench --site mysite.local backup --with-files`.
2. Install 2.0 and run `migrate`. A patch renames the records before anything else: Zoom Meeting → **Online Meeting**, Zoom Account → **Meeting Account**, Zoom Host → **Meeting Host**, Zoom Meeting Instance → **Meeting Instance**, Zoom Participant Session → **Meeting Participant Session**, Zoom Recording → **Meeting Recording**, Zoom Webinar Panelist/Registrant → **Webinar Panelist/Registrant**, and the Sync Conflict, Usage Daily, Webhook Event, API Log and Audit Trail records likewise. Links, user permissions, comments and versions follow; field names do not change. Existing accounts become **Platform = Zoom**.
3. Restart and hard-refresh the browser. Addresses change (`/app/zoom-meeting` → `/app/online-meeting`); update bookmarks and any API client that uses `/api/resource/Zoom Meeting`.
4. **ClickHouse and Superset:** in `clickhouse_sync`, sync the renamed DocTypes, so the views become `v_online_meeting`, `v_meeting_instance`, `v_meeting_host`, `v_meeting_participant_session`, `v_webinar_registrant` (check the names it creates). Then in Superset import each `*_datasets.zip` under **Datasets → Import** with **Overwrite**, then the matching `*_superset.zip` under **Dashboards → Import**. Build them with the generators in `superset/` (`python3 datasets_only.py <dashboard zip> <datasets zip>`); set `ZOOMOPS_LEGACY_VIEWS=1` while your views still have the old `v_zoom_*` names.
5. The audit trail keeps verifying: entries written before 2.0 are checked against their original names.

**Follow the latest code:** `git checkout main && git pull`, then `migrate`, `clear-cache` and restart. `main` may contain unreleased changes.

**Installed from the zip:** unzip the new zip over `apps/zoomops` as in [Installation](#1-get-the-app), then `migrate`, `clear-cache` and restart.

**Making a release (maintainers):** add the version to `CHANGELOG.md`, set `__version__` in `zoomops/__init__.py`, commit, then `git tag -a v1.1.0 -m "ZoomOps 1.1.0" && git push origin main v1.1.0`.

## License

ZoomOps is licensed under the **MIT License** (SPDX: `MIT`); see [license.txt](license.txt). In short, anyone who receives a copy may use, modify and redistribute it, including in commercial products, as long as the copyright and licence notice are kept. It comes without warranty.

The copyright holder line in `license.txt` is still blank (`Copyright (c) 2026`); add your organisation's name there. If ZoomOps should stay internal, a proprietary licence may suit better; ask whoever handles legal matters. The repository being private does not change the licence terms for anyone who receives a copy.

Third-party software (Frappe, Zoom's API, Superset, ClickHouse) is used under its own terms; ZoomOps bundles none of it.

## Support

| Need | Where to go |
| --- | --- |
| How do I…? | This README, then the maintainer |
| Bug reports and feature requests | [GitHub issues](https://github.com/sharif-basha/zoomops/issues) (see [Contributing](#contributing)) |
| What changed in a version | [CHANGELOG.md](CHANGELOG.md) |
| Sync or Zoom errors | The account's **Last Sync Result**, the meeting's **Last Sync Error**, **Meeting API Log**, Desk **Error Log** |
| Zoom account, licences, scopes | Your Zoom account owner, or [Zoom support](https://support.zoom.com) |
| Security issues | See [Security](#security) |

**Supported versions:** the latest release receives fixes. Support is provided by the maintainer on a best-effort basis.

## Security

Report vulnerabilities privately to the maintainer (GitHub `sharif-basha`), not in issues or pull requests. Include what you found, how to reproduce it, the version and the possible impact.

How ZoomOps protects data:

- Zoom secrets and webhook tokens are stored encrypted; tokens are cached in Redis and never logged. Request bodies in the API log are redacted.
- Webhooks are verified with Zoom's HMAC signature and rejected when older than 5 minutes.
- Roles and record-level rules limit who sees which meetings and recordings; recording share links and passcodes are visible to Admins only.
- **Meeting Audit Trail** is insert-only and hash-chained; the chain is verified nightly (result in ZoomOps Settings).
- NAS copies played or downloaded through Frappe are permission-checked and audited per access. The NAS paths shown to Admins and Managers bypass this: whoever has a NAS login to `zoom-recordings` can open files directly, so give NAS access sparingly (read-only where possible).

Securing the NAS share (recommended, since the server has full access to it):

1. **NFS Permissions:** only the Frappe server's IP; remove subnet rules or make them read-only.
2. **Firewall** (DSM → Security → Firewall): allow NFS (ports 111, 2049, 892) only from the Frappe server.
3. **Quota** on `zoom-recordings` (Shared Folder → Edit → Advanced).
4. **Snapshots:** install Snapshot Replication and schedule **immutable** snapshots of `zoom-recordings` (DSM 7.2+), so a compromised server cannot delete them.
5. NFSv3 is unencrypted; keep the server and NAS on a trusted network, or use NFS with Kerberos (krb5p) or SMB3 encryption.
6. Agree a retention period for recordings (personal data) with whoever owns data protection, and set **Keep Storage Copies For (months)**.

## Acknowledgements

- [Frappe Framework](https://frappe.io/framework): the platform ZoomOps is built on.
- [Zoom API](https://developers.zoom.us): meetings, webinars, reports and recordings.
- [Apache Superset](https://superset.apache.org) and [ClickHouse](https://clickhouse.com): optional dashboards, via the `clickhouse_sync` app.

## Maintainers

- **sharif-basha** ([GitHub](https://github.com/sharif-basha)): owner and maintainer.
