# ZoomOps for Frappe

Manage meetings and webinars across several Zoom accounts from Frappe Desk: schedule, edit and cancel them; sync changes in both directions; track attendance; and keep an audit trail of every Zoom API call and meeting change.

Built for Frappe v15 (also targets v16). Sized for about 10 separate Zoom accounts, each connected with its own Server-to-Server OAuth app.

## What you get

| Area | Included |
| --- | --- |
| Accounts | One `Zoom Account` per Zoom account (Server-to-Server OAuth). Encrypted secrets, cached tokens with a refresh lock, **Test Connection**, **Sync Now** |
| Meetings | Create / edit / cancel from Desk (scheduled, recurring, instant). Double-booking check per host. **Find Free Account** across all accounts. Start, join link, invitation copy |
| One form for both | **Zoom Meeting** holds meetings *and* webinars: pick **Type = Meeting or Webinar** at the top and only the matching fields are shown. One list, one calendar, one Control Room |
| Webinars | Create / edit / cancel webinars (one-off and recurring). Panelists with personal join links. Registration (auto or manual approval), registrant list with **Approve / Deny** in bulk, **Add Registrant**. Registered-vs-attended and no-show rate |
| Sync | Webhooks for near-real-time updates when your server is reachable from the internet. Without webhooks, the 15-minute sync also picks up what is running now, today's finished runs, meetings deleted in Zoom and meetings converted to webinars. Three-way merge with conflict records you resolve side by side |
| Attendance | Live join/leave from webhooks, then replaced by Zoom's participant report. Per-meeting metrics: unique attendees, peak concurrency, minutes attended, attendance %, late joiners. Daily usage rollups |
| Reports | Account Usage Summary, Meeting Attendance Detail, Webinar Attendance, Host Activity, Sync Health |
| Desk | **Zoom Control Room** page (live operations dashboard), ZoomOps workspace with number cards and charts, a calendar (colour per account) and a per-meeting insights chart |
| Superset | Optional import bundles for Superset on ClickHouse (via `clickhouse_sync`): Zoom Analytics and a Zoom Control Room. See `superset/README.md` |
| Security | Roles: ZoomOps Admin / Manager / User / Auditor. Record-level rules for ZoomOps Users. HMAC-verified webhooks |
| Audit | Zoom API Log (every call, secrets redacted). Zoom Audit Trail (insert-only, hash-chained, verified nightly) |

---

## 1. Copy the app from Windows into WSL

You need a working Frappe bench inside WSL (for example `~/frappe-bench` with a site such as `mysite.local`). Check it first:

```bash
cd ~/frappe-bench && bench version
```

Then copy the zip from Windows into WSL and unzip it inside the bench's `apps` folder. Do this from the **WSL terminal**, not Windows Explorer. Unzipping inside Linux keeps file permissions correct and avoids stray `Zone.Identifier` files.

```bash
# 1. Find your Windows user name if you are not sure
ls /mnt/c/Users/

# 2. Copy the zip from your Windows Downloads folder into WSL
cp /mnt/c/Users/<YourWindowsUser>/Downloads/zoomops.zip ~/

# 3. Unzip it into the bench's apps folder
sudo apt-get install -y unzip        # only if unzip is missing
unzip -o ~/zoomops.zip -d ~/frappe-bench/apps/

# 4. Check: you should see pyproject.toml, README.md and a zoomops/ folder
ls ~/frappe-bench/apps/zoomops
```

Do not run the bench from `/mnt/c/...`. Keep everything under your Linux home folder; it is much faster and avoids permission problems.

## 2. Install into your site

```bash
cd ~/frappe-bench

# Make it a git repo so bench tooling treats it like other apps
cd apps/zoomops && git init -q && git add -A && git commit -qm "ZoomOps 0.1.0" && cd ../..

# Install the Python package into the bench environment
./env/bin/pip install -e apps/zoomops

# Register the app with the bench (adds a line to sites/apps.txt if missing)
grep -qx "zoomops" sites/apps.txt || { sed -i -e '$a\' sites/apps.txt; echo "zoomops" >> sites/apps.txt; }

# Install on your site (replace mysite.local)
bench --site mysite.local install-app zoomops
bench --site mysite.local enable-scheduler
bench --site mysite.local clear-cache
```

Then start or restart the bench:

- Development: `bench start` (this also runs the workers and scheduler)
- Production: `sudo supervisorctl restart all` (or `bench restart`)

Open Desk. You should see a **ZoomOps** workspace in the sidebar.

## 3. Prepare each Zoom account (repeat 10 times)

Do this once per Zoom account, signed in to [marketplace.zoom.us](https://marketplace.zoom.us) as that account's **owner or an admin** with permission to create Server-to-Server OAuth apps.

1. **Develop → Build App → Server-to-Server OAuth App**. Name it `ZoomOps`.
2. On **App Credentials**, copy the **Account ID**, **Client ID** and **Client Secret**.
3. On **Information**, fill in the required company and contact fields.
4. On **Scopes**, add the scopes below. Zoom's scope picker uses granular names; search for these and tick the `:admin` variants:
   - Meetings: view a meeting, list meetings, create, update and delete meetings, view meeting invitation
   - Past meetings: view past meeting, list past meeting instances, list past meeting participants
   - Users: view a user, list users
   - Reports: view meeting participant report
   - Recordings: list a user's recordings (needed for recordings without webhooks)

   Exact scope names (always pick the `:admin` version, never `:master`):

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
   | Recordings | `cloud_recording:read:list_user_recordings:admin`; to copy files to the NAS also `cloud_recording:read:recording:admin` and `cloud_recording:read:list_recording_files:admin` |

   If Zoom later says *"does not contain scopes: [...]"*, add exactly the scope it names. On older apps that use classic scopes, add `meeting:read:admin`, `meeting:write:admin`, `webinar:read:admin`, `webinar:write:admin`, `user:read:admin`, `report:read:admin`, `recording:read:admin`.
5. On **Feature**, turn on **Event Subscriptions**, click **Add Event Subscription**, and copy the **Secret Token** shown there. Leave this page open; you will paste the endpoint URL in step 4 below.

## 4. Connect the accounts in ZoomOps

1. In Desk go to **Zoom Account → New**.
2. Enter an Account Name (e.g. `Sales-1`), pick a calendar colour, and paste the **Account ID**, **Client ID**, **Client Secret** and **Webhook Secret Token**.
3. Add yourself (and any owners) under **Account Admins**. Save.
4. Copy the **Webhook Endpoint URL** shown on the form (Actions → Copy Webhook URL). Back in Zoom, paste it as the **Event notification endpoint URL**, click **Validate**, then add these events:
   - Meeting: created, updated, deleted, started, ended, participant joined, participant left
   - Webinar: created, updated, deleted, started, ended, participant joined, participant left, registration created, registration approved, registration denied, registration cancelled
   - Recording: all recordings have completed (optional)
   - User: created, updated (optional)
5. Save the subscription, then **Activate** the app in Zoom.
6. In ZoomOps click **Test Connection**. It pulls the account's users as Zoom Hosts. Then use **Actions → Sync Now** to import upcoming meetings, and **Backfill Past Meetings** to import the last 7 days of meetings that already happened.

### Webhooks need a public HTTPS address

Zoom must be able to reach your site over the internet. A bench running in WSL on your PC is not reachable from the internet, so:

- **Without webhooks** everything still works, just slower: meetings sync every 15 minutes, and attendance is pulled from Zoom's reports after each meeting (paid Zoom plans only).
- **For testing webhooks from WSL**, use a tunnel, for example Cloudflare's quick tunnel:

  ```bash
  curl -L https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb -o cloudflared.deb
  sudo dpkg -i cloudflared.deb
  cloudflared tunnel --url http://localhost:8000
  ```

  It prints an `https://….trycloudflare.com` address. Then:

  ```bash
  bench use mysite.local                       # serve this site for any host name
  bench --site mysite.local set-config host_name https://<your-tunnel>.trycloudflare.com
  ```

  Re-save each Zoom Account so its Webhook Endpoint URL uses the tunnel address, and paste that into Zoom. Quick-tunnel addresses change on every restart; for production deploy on a server with a fixed domain and HTTPS.

## 5. Give people access

Assign roles in **User → Roles**:

| Role | Can do |
| --- | --- |
| ZoomOps Admin | Everything: accounts, settings, all meetings, logs |
| ZoomOps Manager | All meetings and analytics. Narrow to some accounts with **User Permission** on `Zoom Account` |
| ZoomOps User | Create meetings; see and edit only meetings they own, host (Zoom Host → Frappe User), or whose account they administer |
| ZoomOps Auditor | Read-only, including Audit Trail and API Log |

Map Zoom hosts to Frappe users in **Zoom Host → Frappe User** (done automatically when emails match).

## 6. Webinars

Meetings and webinars share one form: **Zoom Meeting**. Set **Type** to **Webinar** and the form shows the webinar fields (Registration, Panelists, webinar settings) and hides meeting-only ones (waiting room, join before host). Type is locked once the session exists in Zoom.

Webinars need the **Zoom Webinars add-on licence** on the host. In ZoomOps, open each such host (**Zoom Host**) and tick **Has Webinar Licence**. It is also ticked automatically once the host has any webinar in Zoom. For webinars, the Host field and **Find Free Account** only offer licensed webinar hosts.

- **New webinar**: ZoomOps → **New Webinar** (or New Meeting and set Type = Webinar). Set the time, choose **Registration** (No Registration / Automatically Approve / Manually Approve), add **Panelists** (name + email), save. When synced, the form shows the attendee join link and registration link, and each panelist row gets a personal join link.
- **Panelists in bulk**: on a webinar, **Panelists → Import Panelists…** — paste a list (one per line: *Name, email*, or just the email; copying two columns from Excel works) or upload a CSV / Excel file with *Name* and *Email* columns. Choose to add to or replace the current list; invalid rows are listed, duplicates skipped. **Panelists → Download Template** gives a sample CSV. Save the webinar to send them to Zoom (in batches of 30). The table also supports Frappe's own Download / Upload.
- **Panelist invitations**: once synced, every panelist row has a **Full Invitation** (topic, time, personal join link, webinar ID, passcode, dial-in numbers). **Panelists → Copy Panelist Invitations** copies all of them at once, ready to paste into email or WhatsApp. (Zoom also emails each panelist its own invitation.)
- **Registrants**: Registrants → View Registrants. Tick people and use **Actions → Approve in Zoom / Deny in Zoom**. **Add Registrant** registers someone manually.
- **After the webinar**: the run appears under **Runs & Attendance**; registrants show **Attended** and minutes; the **Webinar Attendance** report shows approved vs attended and the no-show rate.
- **Lists**: the Zoom Meeting list has **Show → Meetings / Webinars / Both** buttons and a **Type** column; the calendar has a **Type** filter.

**Meetings converted to webinars (or back) in Zoom**: when Zoom keeps the same ID, ZoomOps updates the *same* record: **Type** switches, the topic and settings follow Zoom, past runs stay linked, and the change is recorded in the form's **Activity** log and in **Zoom Audit Trail** as "Converted from Meeting to Webinar in Zoom". Detected by the 15-minute sync, **Check in Zoom**, or the `meeting.converted_to_webinar` / `webinar.converted_to_meeting` webhooks (add them to the event subscription).

**Upgrading from a version with a separate Zoom Webinar DocType**: `bench migrate` runs a patch that moves every webinar into Zoom Meeting (new names `ZM-…`), together with panelists, registrants, attendance and conflicts, then removes the old DocType. Old audit records are left unchanged; the old → new name mapping is recorded as an audit entry "Webinars Merged into Zoom Meeting".

## Zoom Control Room

One page for watching all accounts: **ZoomOps → Control Room**, or `/app/zoom-control-room`. It reads the live Frappe data (no ClickHouse needed) and refreshes every 30 seconds. Each user sees only the accounts and meetings their ZoomOps role allows. (It replaces the earlier Live Board; the old `/app/zoom-live-board` address redirects here.)

- **Filters**: Zoom Account, Type (Meeting / Webinar), Host, and a period (default: last 7 days).
- **Today and right now**: tiles for planned, running, completed, not held / overdue, people, hours delivered, accounts busy and still to come.
- **Today by account**: a timeline row per account with today's sessions as bars and a red "now" line. Beside it: a live timer, people in the meeting and a Join link for what's running, or a countdown to the next session. Under the account name: today's count, done, next 7 days, sync problems, and a red flag if the Zoom connection needs attention.
- **Running now** and **Starting in the next 2 hours** tables.
- **Today's run sheet**: planned vs actual start and length. Red when more than 10 minutes late or attendance under 50%; amber when overrunning by more than 10 minutes.
- **Needs attention**: not held, should be running, late start, overran, no attendees, low attendance, sync problem.
- **Selected period**: sessions per day by outcome, hours planned vs delivered, how long people stayed, internal vs external, joining behaviour, completed sessions (plan vs actual), account and host scorecards, and the participant log (latest 500 on screen; the menu downloads the full log or today's run sheet as CSV).

Without webhooks, "running now" and attendee data are up to 15 minutes behind Zoom, and the attendee list arrives after a meeting ends (paid Zoom plans).

## Recordings

Zoom cloud recordings appear as **Zoom Recording** records, each linked to its Zoom Meeting and to the run it was made in. They show on the meeting's and the run's **Connections**, and in the **Zoom Recording** list (filter by account, host, type or meeting).

- **New recordings**: every 15-minute sync pulls the last 2 days of recordings for every host. A file still *processing* in Zoom is updated to *completed* on a later sync. With webhooks, the `recording.completed` event adds them straight away.
- **Older recordings**: open a **Zoom Account** → **Actions → Import Recordings…** and choose 30, 90, 180 or 365 days. Runs in the background; the result appears in **Last Sync Result**.
- Each record has the topic, host, start and end, file type and size, status, the **Play URL**, the meeting's **Share URL** and the recording **Passcode**. Playing a recording follows the account's Zoom sharing settings.
- Needs the scope `cloud_recording:read:list_user_recordings:admin` on each Zoom app and cloud recording on the Zoom plan. If the scope is missing, the sync still runs and **Last Sync Result** names the scope to add.
- Recordings in Zoom's trash are skipped. Local recordings (saved on the host's computer) never reach Zoom's API.

## Storing recordings on a Synology NAS

ZoomOps can download every finished cloud recording (video, audio, transcripts and captions, chat) into a shared folder on a NAS and play it back from there. Zoom keeps its copy; ZoomOps never deletes anything in Zoom.

### 1. On the Synology (DSM)

1. **Control Panel → Shared Folder → Create**: name `zoom-recordings` on the volume you want (e.g. `volume1`).
2. **Control Panel → File Services → NFS**: tick **Enable NFS service** (NFSv4.1).
3. **Shared Folder → zoom-recordings → Edit → NFS Permissions → Create**:
   - **Hostname or IP**: the IP of each Frappe server (for the WSL server, the Windows PC's IP), or your office subnet such as `192.168.1.0/24`
   - **Privilege**: Read/Write · **Squash**: Map all users to admin · **Security**: sys
   - Tick **Allow connections from non-privileged ports** (needed for WSL)
   - The **Mount path** shown at the bottom (e.g. `/volume1/zoom-recordings`) is what you mount below.

### 2. On each Frappe server (needs sudo)

```bash
sudo apt install -y nfs-common
sudo mkdir -p /mnt/zoom-recordings
sudo mount -t nfs -o vers=4.1 NAS_IP:/volume1/zoom-recordings /mnt/zoom-recordings
touch /mnt/zoom-recordings/test && rm /mnt/zoom-recordings/test && echo writable
# mount automatically after a restart
echo 'NAS_IP:/volume1/zoom-recordings /mnt/zoom-recordings nfs vers=4.1,_netdev,nofail 0 0' | sudo tee -a /etc/fstab
```

On **WSL**, also make WSL mount it when it starts: add to `/etc/wsl.conf`

```ini
[boot]
command = mount -a
```

then in Windows PowerShell run `wsl --shutdown` and reopen Ubuntu. If NFS will not connect from WSL, use SMB instead: enable **SMB** on the Synology, then

```bash
sudo apt install -y cifs-utils
printf 'username=NAS_USER\npassword=NAS_PASSWORD\n' | sudo tee /root/.smb-zoom >/dev/null && sudo chmod 600 /root/.smb-zoom
sudo mount -t cifs //NAS_IP/zoom-recordings /mnt/zoom-recordings -o credentials=/root/.smb-zoom,uid=$(id -u),gid=$(id -g),vers=3.0,iocharset=utf8
```

(type the NAS password into that file on the server yourself; use a NAS user with access to only this folder).

### 3. In ZoomOps

1. Add the scopes `cloud_recording:read:recording:admin` and `cloud_recording:read:list_recording_files:admin` to each Zoom app (if a download is refused, the recording's **Last Download Error** names the scope Zoom wants).
2. **ZoomOps Settings → Recording Storage (NAS)**: tick **Copy Recordings to Storage Folder**, set **Storage Folder** to `/mnt/zoom-recordings`, choose the file types, **Save**.
3. **Recording Storage → Check Storage Folder**: confirms the server can write there, shows free space and writes a marker file `.zoomops-storage` (do not delete it).
4. **Recording Storage → Copy Existing Recordings** to copy what is already in ZoomOps. Use **Import Recordings…** on each Zoom Account first to bring in older ones.

Turn storage on in **one** Frappe site only (both servers would otherwise download the same files; if they do share a folder, a file already saved is not downloaded twice).

### How it works

- Every 5 minutes up to 20 pending files are handed to background downloads (long queue). A file still *processing* in Zoom waits.
- Files are saved as `Account/YYYY/MM/YYYY-MM-DD HHMM Topic/<recording type>_<id>.<ext>`, written under a temporary name, checked against Zoom's size, then renamed. Failed downloads are retried up to 5 times; then the recording shows **Failed** with **Retry Copy to Storage**.
- If the NAS is not mounted, the marker file is missing and ZoomOps writes nothing (so it never fills the server's own disk); the reason is shown in **Storage Folder Check**.
- Files Zoom offers no download for (such as AI summaries) are marked **Not Selected**.
- On a **Zoom Recording**: **Storage Copy** (Pending / Downloading / Saved / Failed / Not Selected / Removed), **Stored As**, size and errors. Saved videos and audio play right on the form; **Play from Storage** and **Download from Storage** stream from the NAS with the same permissions as the record (seeking works). **Open in Zoom** still uses Zoom's link.

### Access, audit and retention

- **Share URL and Passcode** on a Zoom Recording are visible only to ZoomOps Admins and System Managers (together they let anyone watch the recording on Zoom).
- **Every play and download** from storage writes a **Zoom Audit Trail** entry (*Recording Played* / *Recording Downloaded*) with the user, IP address, browser and file. One entry per person, recording and action within 30 minutes, so seeking in a video does not flood the trail.
- **Keep Storage Copies For (months)** in ZoomOps Settings (0 = forever). Every night at 03:00 copies older than that are deleted from the storage folder, the recording is marked **Removed**, and each deletion is written to the audit trail as *Recording Copy Removed (Retention)*. The Zoom Recording record and Zoom's own copy are not touched. Files deleted over NFS bypass the Synology recycle bin; use snapshots (below) if you need a safety net.

### Securing the NAS share

The server has full read/write access to `zoom-recordings` (NFS with *Map all users to admin*), so protect the folder on the NAS side:

1. **NFS Permissions**: keep only the rule for the Frappe server's IP; remove subnet rules or make them Read only.
2. **Firewall** (Control Panel → Security → Firewall): allow NFS (ports 111, 2049, 892) only from the Frappe server.
3. **Quota** (Shared Folder → Edit → Advanced) so the folder cannot fill the volume.
4. **Snapshots**: install **Snapshot Replication**, schedule snapshots of `zoom-recordings`, and mark them **immutable** (DSM 7.2+). A compromised server can then delete files but not the snapshots. Optionally replicate to a second NAS or site.
5. NFSv3 is unencrypted on the network. Keep the server and NAS on a trusted network segment; for encryption in transit use NFS with Kerberos (krb5p) or SMB3 with encryption.
6. Decide a retention period with whoever owns data protection (recordings contain personal data) and set it above.

## Deleted or cancelled in Zoom

When a meeting or webinar is deleted in Zoom, ZoomOps marks the record **Deleted Remotely** (it is kept for audit and analytics, and becomes read-only). This is picked up by the `meeting.deleted` / `webinar.deleted` webhooks, by the 15-minute sync, or immediately with **Check in Zoom** on the form. Each change is written to **Zoom Audit Trail** as "Meeting Deleted in Zoom" or "Webinar Deleted in Zoom".

## Importing past meetings

The regular sync imports **upcoming** meetings. To bring in meetings that already happened, open a **Zoom Account** and click **Actions → Import Past Meetings…**, then choose 30, 90 or 180 days (Zoom keeps report data for about 6 months).

- Uses Zoom's usage report for each host (needs a paid plan and the report scope for user meetings; if Zoom refuses, the error names the scope to add). Without it, it falls back to the meetings Zoom still lists as *previous*.
- Each past run becomes a **Zoom Meeting Instance** with actual start, end, duration and attendee count; the attendee list follows within minutes (finalize job).
- Meetings that no longer exist in Zoom are created with status **Completed** (shown as *Past*): read-only history records. Ones that still exist in Zoom are imported as normal, editable meetings.
- Past webinar runs are added for webinars already in ZoomOps.
- The result is shown in **Last Sync Result**, e.g. *History (90 days): 37 meetings/webinars added, 112 past runs imported*.

## 7. Day-to-day use

- **New meeting**: ZoomOps → New Meeting. Pick an account and host, or set the time first and click **Find Free Account** to see which accounts have a free licensed host. Save. The status shows **Pending** and turns **Synced** within a few seconds when the worker has created it in Zoom.
- **Edit**: change the form and save. Changes made in Zoom flow back by webhook or the 15-minute sync.
- **Conflicts**: if the same field was changed in both Desk and Zoom, the meeting shows **Conflict**. Open it, click **Resolve Conflict**, compare, and choose **Keep Desk Version** or **Keep Zoom Version**.
- **Cancel**: Actions → Cancel in Zoom. The record stays for audit and analytics.
- **Attendance**: open a Meeting Instance for the chart and attendee table, or run **Meeting Attendance Detail**.
- **Connections**: the bottom of every Zoom Meeting form lists, with counts, its runs (Zoom Meeting Instance), recordings, attendees (Zoom Participant Session), webinar registrants, sync conflicts and audit entries; click one to open the filtered list, or **+** to add. Each Zoom Meeting Instance lists its own attendees and recordings the same way.
- **Check in Zoom**: on any meeting or webinar, fetches it from Zoom now and applies changes (time, topic, conversion to webinar, deletion) without waiting for the sync.
- **Watching the day**: open the **Control Room**.

## Scheduled jobs

| When | Job |
| --- | --- |
| Every 5 min | Retry pending meeting pushes; finalize attendance for ended meetings; retry stuck webhooks; download pending recordings to the NAS (one batch job, about 3 minutes at a time, so syncs are not held up) |
| Every 15 min | For every enabled account: sync hosts and upcoming meetings (each one is also fully re-read from Zoom at least once a day, so settings, passcode and recurrence changes made in Zoom arrive too), mark meetings deleted in Zoom, refresh what is running now, import today's finished runs, pull the last 2 days of cloud recordings |
| 01:15 daily | Backfill past meeting instances (last 2 days, set in ZoomOps Settings) |
| 02:30 daily | Daily usage rollups |
| 03:00 daily | Delete storage copies past their retention; delete logs past retention; verify the audit hash chain |

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Meeting stays **Pending** | Workers must be running (`bench start` in dev, supervisor in production). Look at the meeting's Last Sync Error, then **Zoom API Log** |
| Test Connection says credentials rejected | Re-copy Account ID / Client ID / Secret; make sure the Zoom app is **activated** |
| Zoom says "URL validation failed" | The Webhook Secret Token in ZoomOps must match Zoom's, the account must be saved first, and the URL must be reachable over HTTPS |
| `invalid signature` in Zoom's webhook logs | The secret token was regenerated in Zoom; paste the new one into the Zoom Account |
| No attendance after a meeting | Free (Basic) Zoom accounts have no participant report API; attendance then comes from webhooks only |
| Nothing runs on schedule | `bench --site mysite.local enable-scheduler`, then check **Scheduled Job Log** |
| `ModuleNotFoundError: No module named 'zoomops'` or old code still running after an update | The web server keeps the old code in memory. Restart: `sudo supervisorctl restart all`, or without sudo `kill -TERM $(pgrep -o -f "gunicorn.*frappe.app"); pkill -f "frappe worker"; pkill -f "frappe schedule"` |
| `No module named 'zoneinfo'` / time zone errors | `./env/bin/pip install tzdata` in the bench folder, then restart |
| Control Room is empty or out of date | Check the account's **Last Sync Result** and that the scheduler is enabled; press **Refresh** on the page |
| A meeting shows **Failed** | Zoom rejected the last Desk change (see Last Sync Error). The sync leaves Failed records alone so your change is not overwritten: fix the field and save again, or use **Check in Zoom** after correcting it |
| Need every Zoom call in Zoom API Log | Successful reads are not logged by default (changes and errors always are). Tick **Log Successful Read Calls** in ZoomOps Settings while troubleshooting |
| Any other error | Desk → **Error Log**, and the **Zoom Webhook Event** list (Failed events have a **Retry** button) |

## Versions and updating

ZoomOps is versioned with Git tags (`v1.0.0`, `v1.1.0`, …). What changed in each version is in **CHANGELOG.md**; GitHub lists the tags under **Releases → Tags**. The installed version shows in Frappe under **Help → About** (Installed Apps).

- **1.0.x**: fixes only. **1.x.0**: new features, usually needs `migrate`. **2.0.0**: something you must act on; the changelog says what.

### See what a server runs

```bash
cd ~/frappe-bench/apps/zoomops && git describe --tags --always
```

`v1.0.0` means exactly that release; `v1.0.0-3-gabc1234` means 3 commits after it (not a release).

### Install a version (recommended)

```bash
cd ~/frappe-bench/apps/zoomops
git fetch --tags origin
git checkout v1.0.0                      # the version from CHANGELOG.md you want
cd ~/frappe-bench
bench --site mysite.local migrate        # new fields, pages and patches; refreshes the workspace
bench --site mysite.local clear-cache
sudo supervisorctl restart all           # production; in development stop and re-run bench start
```

Then hard-refresh the browser (Ctrl+Shift+R). Git says the server is in "detached HEAD" state: that is normal when you check out a tag. For the next version, repeat with the new tag.

### Roll back

Run the same commands with the previous tag (e.g. `git checkout v0.7.0`), then `migrate` and restart. Rolling back does not undo database changes: fields a newer version added stay (unused), and data written meanwhile is kept. Take a backup before installing a major version: `bench --site mysite.local backup --with-files`.

### Follow the latest code instead

```bash
cd ~/frappe-bench/apps/zoomops && git checkout main && git pull
```

then `migrate`, `clear-cache` and restart as above. `main` can contain changes not yet released.

### Installed from the zip

```bash
cp /mnt/c/Users/<YourWindowsUser>/Downloads/zoomops.zip ~/
unzip -o ~/zoomops.zip -d ~/frappe-bench/apps/
cd ~/frappe-bench
bench --site mysite.local migrate
bench --site mysite.local clear-cache
bench restart                            # or stop and re-run bench start
```

### Making a new version (for developers)

1. Add the changes under a new heading in `CHANGELOG.md` (newest at the top).
2. Set `__version__` in `zoomops/__init__.py` to the same number.
3. Commit, then tag and push: `git tag -a v1.1.0 -m "ZoomOps 1.1.0" && git push origin main v1.1.0`.

## Uninstall

```bash
bench --site mysite.local uninstall-app zoomops
```

## App layout

```text
zoomops/
├── pyproject.toml
└── zoomops/
    ├── hooks.py            # scheduler, permission hooks, install hooks
    ├── auth.py             # S2S OAuth tokens + Redis lock
    ├── zoom_client.py      # the only code that calls Zoom; logs every call
    ├── meetings.py         # push to Zoom, apply from Zoom, three-way merge (meetings + webinars)
    ├── webinars.py         # panelists and registrants
    ├── recordings.py       # cloud recordings: 15-minute pull and Import Recordings
    ├── archive.py          # copy recordings to the NAS storage folder; play/download from it
    ├── controllers.py      # validation for Zoom Meeting (meetings and webinars)
    ├── live_board.py       # today's per-account timeline (shown in the Control Room)
    ├── control_room.py     # data for the Zoom Control Room page
    ├── patches/            # merge_webinars_into_meetings, fill_panelist_invitations, fill_recording_details
    ├── sync.py             # 15-minute reconcile, backfill
    ├── webhooks.py         # verified webhook inbox + event handlers
    ├── analytics.py        # attendance metrics, finalize, daily rollup
    ├── permissions.py      # record-level rules for ZoomOps User
    ├── audit.py            # hash-chained audit trail
    ├── api.py              # whitelisted methods used by Desk buttons
    ├── tasks.py            # scheduler entry points
    ├── install.py, setup_desk.py
    └── zoomops/            # module: 16 DocTypes (incl. child tables), 5 reports, Zoom Control Room page
superset/                   # Superset import bundles + generators (see superset/README.md)
```
