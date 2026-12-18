# StormChase

StormChase is a local Windows web app served with NiceGUI. Its Python server
fetches DWD reflectivity, radial velocity, rain echoes, and lightning while
running. Supabase is used for pseudonymous report identities, community reports,
and shared KONRAD3D cell-tracking and movement-prediction snapshots.

## Milestone

On 17 November, from approximately 5–6 PM, StormChase produced its first
(pretty much) verified tornado projection in a case near the Belgium-France
border, at Estinnes. The projection was issued with a 15–30% tornado risk and
was subsequently supported by a tornado debris signature observed across all
three radar parts: correlation coefficient (CC), velocity, and reflectivity.
Keraunos later reported a damaging wind phenomenon at Boiry-Becquerelle in
Pas-de-Calais, France, but noted that Doppler data showed no distinct rotation
and that the event's nature was still under investigation. That report does not
confirm a tornado at Estinnes or in Belgium
([Keraunos report](https://www.keraunos.org/actualites/fil-infos/2026/novembre/tornade-possible-boiry-becquerelle-pas-de-calais-arras-17-novembre-2026)).

## Run from source

Use Python 3.12 on Windows:

```powershell
python -m pip install -r requirements.txt
py -3.12 main.py
```

The app opens in your default browser at `http://127.0.0.1:8080`. It is bound to
localhost because authentication and UI state are currently shared by the
server process. Do not expose it to your network or deploy it for multiple users
without first moving authentication and UI state into per-browser sessions.
Stop the process with Ctrl+C.

The map uses OpenStreetMap tiles with attribution and shows Germany's country
outline. An internet connection is required for the background map. Zoom with
the mouse wheel or map controls; **Germany** returns to the full map view.

The live map's radar-product selector switches between reflectivity (dBZ) and
radial velocity (m/s). Radar frames and rotation detections are fetched during
the regular five-minute data updates. In velocity mode, click the map to
select the nearest active DWD Doppler station; its radar coverage is shown in
its correct map position. DWD's volume-scan mesocyclone detections are overlaid
as rotation symbols with five intensity levels: green (1), yellow (2), orange
(3), red (4), and pink/purple (5). Each symbol also identifies the reported
mesocyclone base and top in km above ground level. These levels and heights
come from DWD's native volume product, rather than being inferred from a
single 2-D velocity sweep. DWD's mesocyclone algorithm analyzes Doppler data
from the multi-elevation radar volumes and reports 3-D detections with
severity and base/top heights. The feed can arrive later than the velocity
image; if it is unavailable, the velocity image still loads and rotation
symbols are omitted until a later refresh. By default, only levels 3–5 are
drawn: DWD's published severity criteria define level 3 as meeting its
deep-mesocyclone thresholds, while levels 1–2 are weaker signatures. A symbol
is shown only when it is within 8 km of a KONRAD3D cell center or when the
reflectivity composite has at least 35 dBZ within 5 km. KONRAD3D supplies cell
centers, not polygon boundaries, so the distance is an approximate overlap
check. The reflectivity threshold is configurable and set to the midpoint of
the requested 30–40 dBZ range. These detections are algorithm guidance, not
confirmation of a tornado or an official warning. See the [DWD mesocyclone
algorithm paper](https://journals.ametsoc.org/doi/10.1175/JTECH-D-16-0230.1)
and [DWD radar product documentation](https://wetterdienst.readthedocs.io/en/latest/data/provider/dwd/radar/index.html).


The integrated publisher runs from this repository on its configured schedule; the app reads shared
KONRAD3D tracking snapshots and movement predictions from Supabase when configured.
KONRAD3D convective cells are shown with their observed movement history and a
dashed, one-hour movement prediction from Supabase when present, with an
ICON-D2 700 hPa wind projection as a local fallback. Wind direction is treated
as the direction the wind comes from. Connected 20–30 dBZ regions are
shown separately as rain echoes, with persistent IDs and fading, directional
movement tracks between scans. Echo patches are buffered by three radar pixels
before grouping, bridging gaps of up to about six pixels; isolated detections
smaller than 25 radar pixels are ignored. Echoes within one pixel of stronger
reflectivity are excluded to separate them from stronger storm cores. This is a
reflectivity-only proxy, not a meteorological precipitation-type classifier.
An internet connection and a valid Windows certificate store are required. If a
data refresh fails, the status bar shows the error and the last successfully
loaded map remains visible.

The **StormAnalyzer outlook** includes an **Outlook analysis** panel below the
map. When device location is enabled, the forecast calculation follows your
current location. Otherwise, enter latitude and longitude in the panel to show
one. Scroll within the panel to run a manual storm-risk calculation using the
same StormAnalyzer scoring.
The two-day risk map evaluates all 744 grid points across its displayed extent
using ICON-D2. Days 3–5 are not included, avoiding the additional ICON-EU grid
requests. Click **Load map** to fetch the outlook; opening the Outlook view does
not make a forecast request. Initial loading can take several minutes due to
upstream request pacing; loading and errors are shown on the map. Use **Refresh
map** to request updated data. Very-low overall-risk areas are hatched, while a
threat map with no qualifying areas reports that no elevated tier was forecast.
Best forecast hours are anchored to the daily grid's issue time, or local
midnight for an Open-Meteo fallback. Fallback ICON-D2 responses are cached
locally until the next Berlin midnight, so reopening does not change the day's
inputs or selected window. The overall risk score is out of 100; tornado,
hail, and wind scores are out of 80. The tornado sub-threat uses a
low-level interaction gate based on 0–500 m shear, 0–1 km storm-relative
helicity and efficiency, hodograph critical angle, LCL, and CIN. The manual
calculator requires all low-level profile inputs. The daily publisher stores
the raw hourly ICON-D2 grid; StormAnalyzer derives profile metrics from the
wind, temperature, humidity, and geopotential-height fields, and estimates
surface-parcel 0–3 km CAPE and LFC locally. A 6000 m LFC value denotes that no
LFC was found in the profile. Cached outlooks missing required raw profile
fields are refreshed before scoring.

Blitzortung / LightningMaps community-network lightning strokes appear as
yellow plus markers for up to 15 minutes on the live and DWD warning maps.
StormChase connects to the lightning feed locally while it is running. The
underlying feed is community-run and non-commercial, can be delayed or
incomplete, and is not an official safety service. Do not use it for life-safety
decisions or as a substitute for a certified lightning-detection feed.


## Local analysis tools

The StormAnalyzer implementation also has a dedicated copy in
[`storm_model/`](./storm_model/), including its calculations, profile
diagnostics, input schema, synthetic example and command-line runner. The
original app and publisher modules remain in place. See the
[model documentation](./storm_model/README.md) for its data flow, units and
limitations. It is an experimental forecast post-processor, not an NWP model.

The live-map sidebar includes a **Measure distance** tool. Activate it and click
two points on the map to draw a straight-line great-circle measurement in
kilometres; start another measurement to replace the previous one. This is a
geographic distance, not a road route or storm-motion estimate.

Select a KONRAD3D cell or rain echo and choose **Copy cell summary** to copy
its coordinates and the currently available reflectivity, severity, area, and
retained track details to the clipboard. The export uses already-loaded
session data and does not make another network request.

The **Data status** tab reports the last observed timestamps and freshness of
the main feeds, including DWD reflectivity and velocity, KONRAD3D tracking,
mesocyclone detections, lightning, the ICON-D2 outlook, and community reports.
Core radar/tracking observations older than 12 minutes and lightning strokes
older than 15 minutes are marked stale; an outlook older than 30 hours is also
marked stale. A failed latest request is shown alongside the last successful
observation where one exists. A stale feed means the displayed observation is
old, not necessarily that the network connection is down.

The same tab includes session-only counters for unique cell/echo IDs observed,
lightning strokes received, completed refresh cycles, and peak simultaneous
cell counts. These counters reset when the application restarts. The
diagnostics, clipboard export, and distance measurement operate on data already
loaded by StormChase and do not add API calls.

## Supabase shared data and reports

The web app fetches DWD reflectivity, velocity, KONRAD3D fallback data, and
lightning directly while running. Rain echoes and rotation detections are
derived locally from those radar frames. The StormAnalyzer outlook reads
today's shared ICON-D2 grid from Supabase when a publisher has populated it,
and otherwise fetches it from Open-Meteo. Point nowcasts are disabled to
conserve API limits. Warning overlays, point lookups, map tiles, and
cell-motion wind projections continue to use live third-party requests. When
configured, Supabase also supplies shared KONRAD3D tracking/prediction
snapshots and authenticated community-report features.

The separate publisher fetches two days of Open-Meteo weather extras and stores
the raw WMO codes, precipitation probabilities and amounts, temperatures,
wind, sunrise/sunset, and UV index in `general_weather_forecasts` and
`general_weather_forecast_points`. The web app loads those values alongside
the ICON-D2 environment from the daily outlook tables, then runs StormAnalyzer
locally for the selected grid point. It combines the WMO condition and
precipitation guidance with ICON-D2 CAPE, CIN, wind, temperature, humidity, and
precipitation to estimate rain, snowfall, freezing-rain, and thunderstorm signals.

1. In the Supabase SQL editor, run
   [`supabase/001_stormchase_schema.sql`](./supabase/001_stormchase_schema.sql).
   It creates the tables, indexes, read policies, authenticated report policies,
   and a `pg_cron` job that limits live-data observations to two hours. The job
   runs every five minutes. Storage cleanup must use the Storage API, not direct
   SQL deletion. Community reports are excluded from live-data retention. Then
   run [`supabase/003_daily_outlook_cache.sql`](./supabase/003_daily_outlook_cache.sql)
   to create the daily outlook cache. Then run
   [`supabase/005_daily_outlook_forecast_points.sql`](./supabase/005_daily_outlook_forecast_points.sql)
   to create the chunked outlook-point table. The web app reads today's
   744-point ICON-D2 grid from that table in 100-row pages so PostgREST row caps
   do not truncate it. Only a trusted publisher using `service_role` can write
   it. The publisher stores each location's `grid_payload` separately, keyed
   by its index and the local `forecast_date` in `Europe/Berlin`, and records
   the API `issued_at` in the daily cache table. If no snapshot is published or
   its required raw profile fields are incomplete, the app fetches Open-Meteo;
   Supabase request errors are shown in the outlook UI instead of silently
   switching data sources. The publisher should refresh the grid once per day;
   a database job retains only today's and yesterday's rows. Then run
   [`supabase/006_general_weather_forecasts.sql`](./supabase/006_general_weather_forecasts.sql)
   to create the shared general-weather tables and their read policies. The
   general-weather workflow publishes its 744 locations in chunks and retains
   today's and yesterday's forecasts. Then run
   [`supabase/004_anonymous_reporters.sql`](./supabase/004_anonymous_reporters.sql)
   to configure pseudonymous report identities and posting limits.
2. In Supabase Auth, enable **Anonymous Sign-Ins**. The first time someone files
   a report, StormChase creates an anonymous Supabase session and asks for a
   unique 3–24 character username (letters, numbers, and underscores). The
   username is tied to that session, cannot be changed, and is attached to each
   report; passwords and email addresses are not collected. The session refresh
   token is stored in Windows Credential Manager. If the saved identity is
   lost, it cannot be recovered, and the old username remains reserved.
   Supabase RLS verifies the session and username for each report. The database
   limits each identity to five reports per ten minutes; because identities are
   anonymous, this does not prevent someone from creating another identity.
   Report text is limited to 2000 characters.
3. The publisher is included in `publisher/` and runs from this repository's
   GitHub Actions workflows. Add these repository **Actions secrets**:

   - `SUPABASE_URL`: the HTTPS URL of this Supabase project.
   - `SUPABASE_SERVICE_ROLE_KEY`: the server-side service-role key. Keep it
     only in GitHub Actions; never add it to `config.py`, the web app, or a
     distributed build.

   The live-data workflow runs every five minutes and publishes radar and
   lightning data without fetching the daily outlook. The separate
   daily-outlook workflow refreshes the shared ICON-D2 grid shortly after
   midnight in Germany (using `--daily-outlook-only`) and can also be started
   manually. The general-weather workflow uses `workflow_dispatch` and can be
   started manually or by cron-job.org. To configure cron-job.org, create a
   fine-grained GitHub token limited to this repository with **Actions: write**
   permission. Configure a POST job to
   `https://api.github.com/repos/OWNER/REPO/actions/workflows/general_weather.yml/dispatches`
   with these headers and body:

   ```text
   Accept: application/vnd.github+json
   Authorization: Bearer YOUR_FINE_GRAINED_TOKEN
   X-GitHub-Api-Version: 2022-11-28
   Content-Type: application/json
   ```

   ```json
   {"ref":"main"}
   ```

   Set the cron-job.org timezone to `Europe/Berlin` and choose the interval you
   want (for example, every three hours, starting at 00:30 so the daily outlook
   has time to publish first). Replace `OWNER/REPO` and `main` with
   your GitHub owner, repository, and default branch. Keep the token in
   cron-job.org's secure header settings; do not put it in the workflow file.
   GitHub Actions and scheduled workflows must be enabled in this
   repository's **Settings → Actions**.

   Supabase Cron can dispatch the live-data workflow every five minutes too.
   To enable that, create a fine-grained GitHub token restricted to this
   `stormchase` repository with **Actions: read and write** permission. Store
   it in Supabase Vault as `stormchase_github_dispatch_token`, then run
   [`supabase/002_github_publisher_scheduler.sql`](./supabase/002_github_publisher_scheduler.sql)
   in the Supabase SQL Editor. This Vault token is separate from the two
   GitHub Actions secrets above. The web app server uses only its public
   publishable key to read snapshots and anonymous Supabase sessions for
   community reports.
4. For local configuration, set the project URL and publishable key in
   `config.py`:

   ```python
   SUPABASE_URL = "https://your-project.supabase.co"
   SUPABASE_PUBLISHABLE_KEY = "sb_publishable_..."
   ```

   The URL and publishable key are public settings. For local development,
   `STORMCHASE_SUPABASE_URL` and
   `STORMCHASE_SUPABASE_PUBLISHABLE_KEY` environment variables override the
   bundled values; the legacy `STORMCHASE_SUPABASE_ANON_KEY` variable is also
   supported. Never put a Supabase secret or `service_role` key in this app's
   source or a distributed build. Windows stores the anonymous session refresh
   token using the system credential store.

Without the URL and publishable key, local live data and outlook still work,
while Supabase tracking and report identities are unavailable. Automated
database-client tests use mocked responses. Verify the live project after
deploying the SQL and configuring the publisher; those services are not
available to the local test suite.

## Case analysis and community warnings

The **Case analysis** tab keeps a local SQLite history at
`%LOCALAPPDATA%/StormChase/analysis.sqlite3` (or `~/.stormchase/`). It tracks
cell reflectivity and movement, stores existing cell-motion projections,
verifies those projections against later KONRAD3D observations, and reports
position, heading and speed errors. It also provides a simple historical-case
similarity view and a local storm-event timeline. These features use already
loaded observations and forecast data; they do not add weather-provider API
requests. Historical similarity is a reflectivity/path-length/duration heuristic,
not a forecast probability or a validated meteorological analogue model.

In velocity mode, StormChase can draw approximate 0.5, 1, 2 and 3 km
radar-beam-centre rings when the DWD ODIM metadata contains the scan elevation
angle and radar-site location. They use a 4/3-Earth propagation approximation,
are relative to the radar site, and are not terrain-corrected AGL heights or a
guarantee of signal coverage. Missing metadata means the overlay is omitted.

### Warning-admin setup

Run [`supabase/007_warning_admin_and_moderation.sql`](./supabase/007_warning_admin_and_moderation.sql)
after migrations 001 and 004, then run
[`supabase/008_fix_warning_audit_trigger.sql`](./supabase/008_fix_warning_audit_trigger.sql).
Then run
[`supabase/009_admin_warning_cancellation_rpc.sql`](./supabase/009_admin_warning_cancellation_rpc.sql).
Migrations 008 and 009 are required for projects that already ran 007. Migration
008 ensures warning audit records are written after their warning row exists
and preserves `updated_at` handling; migration 009 routes cancellation through
a database-checked admin RPC rather than granting direct table updates.
Together, these migrations create the public read-only warning feed,
database-enforced admin-only issue/cancel permissions, warning audit records,
report-verification states (`unverified`, `under_review`, `corroborated`,
`rejected`), report-review audit records, and a five-minute warning-expiry job.

To grant warning-issuer/moderator access, the Supabase project owner should
find the user's UUID under **Authentication → Users** after that user has signed
into StormChase once, then run the following in the SQL editor:

```sql
insert into public.stormchase_admins (user_id)
values ('AUTH_USER_UUID')
on conflict (user_id) do nothing;
```

Only the project owner should run this statement. Membership is checked by a
database function and enforced again by Row Level Security. A local setting,
username, or client-side flag cannot grant admin access. Never put a Supabase
`service_role` key in the web app.

Active community warnings covering the selected device or manual location are
shown as a colored banner above the map. Selecting a warning area on the map or
the banner prompts to open its headline, severity, description, issue/expiry
times, and unofficial-warning notice. On the DWD warning map, clicking a
warning area checks for and offers the official DWD warning details.

### Community-warning severity levels

These are display tiers for **unofficial StormChase community polygons**, not
official DWD/NWS warnings or a German legal warning scale:

- **Damaging wind:** NWS severe-thunderstorm Base (58 mph / 93 km/h),
  Considerable (70 mph / 113 km/h), and Destructive (80 mph / 129 km/h).
- **Hail:** NWS Base (1.00 in / 25 mm), Considerable (1.75 in / 44 mm),
  and Destructive (2.75 in / 70 mm).
- **Tornado:** NWS Base, Considerable/PDS, and Catastrophic/Tornado Emergency.
  The highest tier requires explicit confirmation of reliable evidence and
  catastrophic impacts. NWS operational guidance also requires supervisor/team
  concurrence; StormChase cannot reproduce that official authorization process
  and does not issue an NWS Tornado Emergency.
- **Heavy rain:** StormChase levels 1–3 map to DWD Warnstufen 2–4:
  15–25 mm/1 h or 20–35 mm/6 h; 25–40 mm/1 h or 35–60 mm/6 h;
  >40 mm/1 h or >60 mm/6 h.

The NWS severe-thunderstorm criteria are US warning standards adapted for a
community display; they are not DWD criteria. Community polygons may be delayed
or incomplete and must never replace DWD WarnWetter, official warnings, or
instructions from local authorities. The Admin tab requires database-authorized
membership. Administrators draw polygons by clicking at least three distinct
vertices on the live or DWD warning map, choose a hazard level and expiry, and
publish the polygon to the shared feed. Warnings expire automatically;
cancellations and report reviews are audited.

Official criteria references: [NWS severe-thunderstorm damage-threat categories](https://www.weather.gov/lot/SevereThunderstormWarningsUpdate),
[NWS tornado impact-based warnings](https://www.weather.gov/media/impacts/Tornado-IBW.pdf),
and [DWD warning criteria](https://www.dwd.de/warnkriterien).
## Location privacy

Browser location is off until you select **Use browser location** and grant the
browser's location permission. StormChase uses the coordinates for the current
session's map and location-based analysis; coordinates are sent to the relevant
weather or warning provider only when that feature requests data for the
selected location. If access is denied or unavailable, enter coordinates
manually instead.

## Data notes

Radar and storm-cell data come from the Deutscher Wetterdienst (DWD). Lightning
strokes come from the Blitzortung.org / LightningMaps.org community network.
Its feed is non-commercial and is not an official safety service. StormChase
is a situational-awareness display, not an official warning service. Continue
to follow official warnings and instructions. The map displays the composite
over an approximate Germany-wide coverage extent. The country outline in
`assets\germany.geojson` is from Natural Earth 1:10m Admin 0 Countries
(public domain). `assets\countries_110m.geojson` is from Natural Earth 1:110m
Admin 0 Countries (public domain) and supplies the outlook's simplified
country borders and coastlines.

