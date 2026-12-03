# Ottawa Transit Reliability Pipeline v1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build every piece of the pipeline and site that can be built and tested without cloud accounts or the OC Transpo key, so the user only has to create accounts, set secrets and apply.

**Architecture:** Python package `transit` (uv, Python 3.12, src layout like Fighterprints). It has two Lambda handlers (collector, static snapshot) shipped as one Docker image; a daily batch (parse raw S3 objects → arrivals/positions/polls Parquet → BigQuery partition loads); a dbt-bigquery project (staging → incremental intermediate → marts); an exporter (marts → JSON) and a plain HTML/JS static site; Terraform for AWS + GCP; GitHub Actions for CI, deploy and the daily run.

**Tech Stack:** Python 3.12, uv, boto3, requests, gtfs-realtime-bindings, pyarrow, google-cloud-bigquery, pytest, moto, ruff; dbt-bigquery; Terraform (aws, google providers); Docker (Lambda base image); GitHub Actions; Cloudflare Pages.

**Spec:** `docs/superpowers/specs/2026-12-03-ottawa-transit-reliability-design.md`

## Global Constraints

- No published number may be invented. The site renders "No data yet" when JSON is missing; sample data lives only under `tests/fixtures/`.
- On time = arrived between 1 minute early and 5 minutes late (−60 s ≤ lateness ≤ 300 s).
- Unit of measure: stop arrival at a timepoint stop. Average minutes late counts early as 0.
- Ghost bus: a scheduled trip with no vehicle pings that service day. Cancelled (trip update `CANCELED`) is reported separately.
- Day incomplete: total collector gaps > 30 min, or any single gap > 10 min starting in 07:00–09:00 or 15:00–18:00 Ottawa time. Incomplete days are excluded from weekly numbers.
- No City of Ottawa / OC Transpo logo or trademark in the site's branding or domain. The footer reads: "Data: OC Transpo open data. Not affiliated with the City of Ottawa or OC Transpo. Updated daily."
- Secrets are never in code: the API key comes from SSM parameter `/transit/octranspo_api_key`.
- Timezone for service days and rush hours: `America/Toronto`.
- Commits stay local. Nothing is pushed or deployed.

## Review Focus

1. A service day crosses midnight (GTFS times like `25:10:00`): arrivals after midnight must count toward the previous service date (trip `start_date`), not the calendar date.
2. The feed returns an error or an empty body: the collector must record a failed poll (metric), not write an empty raw object, and must not crash the schedule.
3. The same ping appears in consecutive polls (bus hasn't reported again): it must not create duplicate arrivals.
4. A bus passes a stop without ever reporting `STOPPED_AT`: the arrival is taken from the first ping past that stop's sequence, marked `method='passed'`.
5. No data exported yet (first deploy): the site must show "No data yet", never zeros or placeholders presented as real numbers.

---

### Task 1: Repo scaffold and config

**Files:** Create `pyproject.toml`, `.gitignore`, `src/transit/__init__.py`, `src/transit/config.py`, `tests/test_config.py`.

**Interfaces — Produces:**
- `transit.config.TZ = ZoneInfo("America/Toronto")`
- `transit.config.FeedConfig(name: str, url: str)`; `load_feeds(env: Mapping[str,str]) -> list[FeedConfig]` reads `FEEDS` JSON like `{"vehicle_positions": "https://...", "trip_updates": "https://..."}`.
- `API_KEY_HEADER = "Ocp-Apim-Subscription-Key"` (Azure API Management default; confirm on the portal).

- [ ] Test `load_feeds` parses two feeds and raises `ValueError` on missing/invalid `FEEDS`.
- [ ] Implement, `uv run pytest` passes, `uv run ruff check` clean. Commit.

### Task 2: Collector Lambda

**Files:** `src/transit/collector.py`, `tests/test_collector.py`.

**Interfaces — Produces:**
- `raw_key(feed: str, polled_at: datetime) -> str` → `raw/feed={feed}/dt={YYYY-MM-DD}/hour={HH}/{YYYYMMDDTHHMMSSZ}.pb.gz` (UTC).
- `poll_feed(feed: FeedConfig, api_key: str, s3, bucket: str, now: datetime, session) -> bool` — GET with header and 10 s timeout; non-200 or empty body → `False`, nothing written; else gzip body to S3, `True`.
- `handler(event, context) -> dict` — loads key from SSM (cached across warm invocations), polls every feed, puts CloudWatch metrics `Transit/Collector` `PollSucceeded` / `PollFailed` (dimension `Feed`), returns `{"ok": n_ok, "failed": n_failed}`. Never raises on a feed failure.

- [ ] Tests (moto S3/SSM/CloudWatch, stub session): key format; success writes gzipped bytes that round-trip; HTTP 500 → False and no object; empty body → False; handler returns counts and doesn't raise when one feed fails.
- [ ] Implement, tests pass, commit.

### Task 3: Static schedule snapshot Lambda

**Files:** `src/transit/snapshot.py`, `tests/test_snapshot.py`.

**Interfaces — Produces:**
- `snapshot_handler(event, context) -> dict` — downloads `STATIC_GTFS_URL` (with key header), sha256s it, compares to `static/latest.json`; if changed writes `static/version={YYYYMMDD}-{sha8}/gtfs.zip` and updates `latest.json` `{"version":..., "sha256":..., "fetched_at":...}`. Returns `{"changed": bool, "version": str}`.

- [ ] Tests: first run stores; same bytes second run → `changed False`, no new object; new bytes → new version.
- [ ] Implement, commit.

### Task 4: Parse realtime feeds

**Files:** `src/transit/parse.py`, `tests/test_parse.py`, `tests/feedgen.py` (builds synthetic GTFS-rt protobufs for tests).

**Interfaces — Produces (dataclasses, frozen):**
- `VehiclePing(vehicle_id, trip_id, route_id, start_date: str|None, stop_id: str|None, stop_sequence: int|None, status: str, lat, lon, ts: int)`; `parse_vehicle_positions(blob: bytes) -> list[VehiclePing]` (skips entities without trip or timestamp; `ts` falls back to feed header timestamp).
- `TripStatus(trip_id, route_id, start_date, schedule_relationship: str, ts: int)`; `parse_trip_updates(blob: bytes) -> list[TripStatus]`.

- [ ] Tests from `feedgen`: fields round-trip, status names are strings (`STOPPED_AT`), missing timestamp falls back to header, `CANCELED` comes through.
- [ ] Implement, commit.

### Task 5: Infer stop arrivals

**Files:** `src/transit/arrivals.py`, `tests/test_arrivals.py`.

**Interfaces — Produces:**
- `Arrival(service_date: date, trip_id, route_id, stop_id, stop_sequence: int, arrived_at: int, method: Literal["stopped","passed"])`
- `infer_arrivals(pings: Iterable[VehiclePing]) -> list[Arrival]`

Rule: dedupe pings on `(vehicle_id, ts)`. Group by `(trip_id, start_date)`, sort by `ts`. For each stop sequence: `stopped` = earliest ping with `STOPPED_AT` at that sequence; else if the stop's id was seen (as current stop) and a later ping has a higher sequence, `passed` = ts of the first such ping. Service date = `start_date` parsed; if missing, Ottawa local date of the trip's first ping.

- [ ] Tests: STOPPED_AT gives `stopped` at earliest ts; repeated identical pings → one arrival; skip-through gives `passed`; trip with `start_date` 20261203 and pings after midnight → service_date 2026-12-03; a stop never passed (trip ends) → no arrival.
- [ ] Implement, commit.

### Task 6: Daily batch (S3 → Parquet → BigQuery)

**Files:** `src/transit/daily.py`, `src/transit/bq.py`, `tests/test_daily.py`.

**Interfaces — Produces:**
- `list_raw_keys(s3, bucket, feed, service_date) -> list[str]` — objects for UTC hours covering 04:00 Ottawa on the service date through 04:00 the next day.
- `build_day(s3, bucket, service_date, out_dir: Path) -> dict[str, Path]` — writes `positions.parquet`, `arrivals.parquet`, `trip_statuses.parquet`, `polls.parquet` (`feed`, `polled_at` from object key, `ok=True`); returns table → path.
- `bq.load_partition(client, table_id: str, path: Path, service_date: date) -> None` — load job into `table$YYYYMMDD`, `WRITE_TRUNCATE`, Parquet, time-partitioned on `service_date`.
- `bq.load_static_version(client, dataset, zip_bytes, version) -> None` — loads `routes, trips, stops, stop_times, calendar, calendar_dates` CSVs with an added `feed_version` column, `WRITE_APPEND`, skipping a version already present.
- CLI: `python -m transit.daily --date YYYY-MM-DD` (defaults to yesterday, Ottawa) runs build + loads + new static versions.

- [ ] Tests (moto S3 with feedgen objects): window selects the right keys across midnight; parquet row counts; polls derived from keys. `bq` tested with a fake client recording calls (destination `$YYYYMMDD`, truncate).
- [ ] Implement, commit.

### Task 7: dbt project

**Files:** `dbt/dbt_project.yml`, `dbt/profiles.yml` (env-var driven, OAuth/service-account), `dbt/models/staging/*`, `dbt/models/intermediate/*`, `dbt/models/marts/*`, `dbt/tests/*`, `dbt/macros/*`.

Models:
- staging: `stg_arrivals`, `stg_trip_statuses`, `stg_polls`, `stg_routes`, `stg_trips`, `stg_stop_times`, `stg_calendar`, `stg_calendar_dates` (static tables filtered to the version in effect per service date via `int_static_version`).
- intermediate: `int_static_version` (service_date → feed_version: latest version fetched on or before the date), `int_scheduled_trips` (active service_ids per date), `int_scheduled_timepoints` (timepoint stop times; GTFS seconds past service-day noon−12h → timestamp), `int_stop_lateness` (incremental, `insert_overwrite` by `service_date`; lateness_s, late_min = greatest(lateness_s,0)/60, on_time), `int_day_completeness`.
- marts: `network_daily`, `route_daily`, `route_weekly` (complete days only), `route_hour`, `otrain_daily` (`var('otrain_route_ids')`, default `['1','2','4']`, confirm against real routes), `collector_health`, `ghost_trips_daily`, `pipeline_cost`.
- tests: generic unique/not_null/relationships/accepted_range; singular `assert_lateness_sane` (|lateness| < 3 h), `assert_no_large_gaps_yesterday`; source freshness on `raw.arrivals` (warn 30 h, error 48 h).

- [ ] `dbt parse` succeeds with the profile's env vars set to dummy values. Commit. (SQL is checked against BigQuery only once the user has an account; note this in the report.)

### Task 8: Exporter and site

**Files:** `src/transit/export.py`, `tests/test_export.py`, `site/index.html`, `site/how-we-measure.html`, `site/findings/index.html`, `site/assets/app.js`, `site/assets/style.css`, `tests/fixtures/site-sample/*.json`.

**Interfaces — Produces:**
- `export_site_data(client, dataset, out_dir: Path) -> list[Path]` writes `data/summary.json` (latest complete day: avg_min_late, pct_on_time, ghost_pct, cancelled_pct, complete), `data/hall_of_shame.json` (top 10 route_weekly), `data/otrain.json`, `data/routes.json` (route → last 7 days + by hour), `data/meta.json` (generated_at, uptime_pct, days_collected).
- Site reads `data/*.json`; on fetch failure or empty, shows "No data yet". Numbers formatted with one decimal.

- [ ] Test exporter with a fake client; JS checked by loading `site/` with `tests/fixtures/site-sample` copied to `data/` in a local preview, and with no data. Commit.

### Task 9: Docker, Terraform, CI, README

**Files:** `Dockerfile`, `infra/aws/*.tf`, `infra/gcp/*.tf`, `.github/workflows/ci.yml`, `.github/workflows/deploy.yml`, `.github/workflows/daily.yml`, `README.md`, `docs/incidents.md`, `docs/setup.md` (the user's account steps).

- Dockerfile: `public.ecr.aws/lambda/python:3.12`; same image, handler chosen by Lambda `image_config.command` (`transit.collector.handler` / `transit.snapshot.snapshot_handler`).
- AWS: S3 bucket (versioning off, public access blocked), ECR, two Lambdas, EventBridge Scheduler (`rate(1 minute)`, `cron(0 9 * * ? *)` UTC), IAM, SSM parameter (placeholder value, `ignore_changes`), SNS topic + email subscription (`var.alert_email`), alarms (Lambda Errors ≥ 1 in 5 min; PollSucceeded sum < 10 over 15 min, missing data = breaching), budget $1, GitHub OIDC role.
- GCP: datasets `raw`, `analytics` (location `var.bq_location`, default `US`), service account for GitHub with BigQuery job user + data editor, billing budget (needs `var.billing_account`).
- CI: ruff, pytest, `terraform fmt -check` + `validate` (both dirs), `dbt parse`. Deploy (manual `workflow_dispatch` until the user enables it): build/push image, `terraform apply`. Daily: `transit.daily`, `dbt build`, export, `wrangler pages deploy site`.
- [ ] `docker build` succeeds; `terraform validate` succeeds (run via the `hashicorp/terraform` image if no local binary); workflows lint as YAML. Commit.
