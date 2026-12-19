# NoSeeTranspo

*Is the bus late again?*

Live: https://noseetranspo.benzpham.workers.dev · [![CI](https://github.com/jesthanpham/noseetranspo/actions/workflows/ci.yml/badge.svg)](https://github.com/jesthanpham/noseetranspo/actions/workflows/ci.yml)

A public site that shows how late Ottawa's buses and O-Train lines actually run. A small AWS Lambda
saves OC Transpo's live vehicle feed every minute. Once a day, a batch job compares where vehicles
actually were with the published schedule, and the site shows the results.

The jokes are in the headlines. The numbers are measured.

> Not affiliated with the City of Ottawa or OC Transpo. Uses OC Transpo open data under the
> City of Ottawa Open Data licence.

## How it works

```mermaid
flowchart LR
  A[EventBridge Scheduler<br/>every minute] --> B[Lambda: collector<br/>Python, Docker image]
  B -->|raw protobuf, gzipped| C[(S3)]
  D[Lambda: snapshot<br/>daily] -->|GTFS static versions| C
  C --> E[GitHub Actions, daily<br/>python -m transit.daily]
  E -->|Parquet partition loads| F[(BigQuery raw)]
  F --> G[dbt build<br/>models + data-quality tests]
  G --> H[(BigQuery analytics)]
  H --> I[python -m transit.export]
  I -->|JSON| J[Static site<br/>Cloudflare Workers]
  B -.metrics.-> K[CloudWatch alarms → email]
```

| Part | Where | What it does |
|---|---|---|
| Collector | `src/transit/collector.py` | Polls each GTFS-realtime feed every minute and saves the raw response to S3. A failed poll writes nothing and counts as a `PollFailed` metric. A feed whose own timestamp is more than 3 minutes old (or missing) is still saved, but counts as `PollFailed` too, so the polls-low alarm catches a feed stuck on an old snapshot. |
| Snapshot | `src/transit/snapshot.py` | Downloads the static schedule daily and keeps a new version whenever it changes, so each day is compared with the schedule in effect that day. |
| Daily batch | `src/transit/daily.py`, `arrivals.py`, `bq.py` | Parses one service day of raw files, works out when each trip reached each stop from its GPS positions along the route shape, and loads date partitions into BigQuery. Also loads recent days an earlier run missed. |
| Models | `dbt/` | Lateness per stop arrival (incremental), ghost buses, collector completeness, the marts the site reads, and BigQuery cost tracking. |
| Site | `site/`, `src/transit/export.py` | Plain HTML and JavaScript reading exported JSON. Shows "No data yet" until there is data. |
| Infrastructure | `infra/aws`, `infra/gcp` | Terraform for every cloud resource, alarms and budgets included. |
| CI/CD | `.github/workflows` | Lint, tests, dbt SQL tests on DuckDB, dbt parse, Terraform validate and a Docker build on every PR; Lambda deploys, only after lint and tests pass, and the daily run on `main`. |

## How we measure

- **On time:** arrived between 1 minute early and 5 minutes late, at a timepoint stop (a stop with an exact scheduled time). A trip's first stop isn't counted: vehicles wait there before leaving, so an "arrival" there would always look early.
- **Average minutes late:** early arrivals count as 0, so they can't cancel out late ones. The network numbers cover buses and the O-Train together; the O-Train lines are also shown on their own.
- **When a vehicle "arrived":** OC Transpo's feed gives each vehicle's GPS position every minute but not which stop it is at. So we lay each position onto the trip's route line and measure how far along the route the vehicle is. A stop's arrival time is worked out from the last position before the stop and the first position at or after it, assuming steady speed between them (`method = interpolated`). If those two positions are more than 3 minutes apart, or one of them is missing, that stop gets no arrival. Accuracy depends on how often the feed updates: a vehicle that stopped between two pings can be off by up to about half a minute, and stops passed during a long gap are left out, not guessed. Positions more than 100 m from the route are ignored, and so are small backward jumps. If a position lands well behind the one before it but fits the one before that, the earlier one was a one-off GPS jump ahead and is thrown away. If two vehicles report the same trip (a replacement, say), each is followed separately and the earliest arrival at each stop counts.
- **Ghost bus:** a scheduled trip with no vehicle positions at all that day and no cancellation notice. A trip we saw but couldn't time at some stops is not a ghost. Reported on its own, not counted as on time or late. Announced cancellations are counted separately. Both shares are published only for complete days where at least 80% of arrivals at scheduled timepoints, and at least 80% of the trips we saw, matched the schedule; otherwise a collector gap or a schedule mismatch would look like missing buses.
- **Incomplete day:** collector gaps total more than 30 minutes, or any single gap over 10 minutes overlaps rush hour (7–9 a.m., 3–6 p.m.). A poll only counts if the feed itself was updated within 3 minutes, so a feed stuck on old data counts as a gap. Days with no polls at all still appear, as incomplete. Incomplete days are shown with a note and left out of weekly rankings.
- **Service day:** a trip counts toward the day it started, even when it runs past midnight.

The same rules, in plainer words, are on the site's "How we measure" page.

## Running it locally

```bash
uv sync --all-extras
uv run pytest
```

The dbt models' SQL logic is tested offline: the tests translate it to DuckDB and run it on small
hand-written days. This can't catch errors only BigQuery raises. The tools aren't project
dependencies, so plain `pytest` skips these tests. To run them:

```bash
DBT_SQL_TESTS=required uv run --with duckdb==2.0.1 --with sqlglot==30.41.0 --with jinja2==3.1.6 --with pyyaml==6.0.4 pytest -q tests/dbt
```

```bash
cd dbt && BQ_PROJECT=any uvx --from 'dbt-core>=1.10' --with 'dbt-bigquery>=1.10' dbt parse --profiles-dir .
```

```bash
python3 -m http.server 8765 --directory site
```

To preview the site with sample numbers, copy `tests/fixtures/site-sample/data` to `site/data` first.
`site/data` is git-ignored and is never published with sample numbers.

dbt runs through `uvx` in its own environment, because dbt-bigquery's protobuf pin conflicts with
`gtfs-realtime-bindings`.

## Setting it up

See [docs/setup.md](docs/setup.md). The order matters: the collector goes live first, because
every day it isn't running is history the site can never get back.

## Is the site still updating?

The `Site freshness check` workflow runs daily at 14:43 UTC (09:43 or 10:43 Toronto), about three and a
half hours after the pipeline starts. It runs `scripts/check_site_fresh.py`, which reads the live
`/data/summary.json` and fails if `latest.service_date` is more than one day before today's date in
Toronto, or if the file is missing, unreachable or malformed. A healthy site is one day behind (the
pipeline publishes yesterday), so two days means the morning's run did not publish. A failed
scheduled workflow emails the repository owner. It uses no secrets and read-only permissions, touches
nothing under `src/`, and can also be run by hand from the Actions tab.

It runs on the same GitHub scheduler as the pipeline, so it cannot notice that scheduler being down
altogether: then neither runs and no email is sent. It catches a pipeline that fails silently, a
dropped pipeline run, and a site that stops publishing.

## Cost

Designed to cost cents a month: Lambda is inside its always-free allowance (one collector
invocation a minute polls every feed, about 43,200 invocations a month in all, plus one snapshot a day,
against 1 million free requests; even if every run lasted the full 30-second timeout at 256 MB, that is
about 324,000 GB-seconds against 400,000 free), S3 holds a few GB, and BigQuery stays inside its free 10 GB of
storage and 1 TB of queries per month. Budgets on both clouds email at the first sign of spend.
dbt's `pipeline_cost` model tracks BigQuery bytes billed per day.

The monthly bill, collector uptime and reliability results will be added here once enough days have
been collected to measure them. `dbt build` runs 36 data tests on every load.

## Decisions and their reasons

- **Raw responses are kept unchanged in S3.** A parsing bug can be fixed and every past day rebuilt (`dbt build --full-refresh` after reloading with `python -m transit.daily --date ...`).
- **BigQuery partitions are loaded with `WRITE_TRUNCATE`.** Re-running a day replaces it; it never doubles it. Rerunning the Daily pipeline workflow with a date also rebuilds the lateness model from that date (`--vars '{rebuild_from: YYYY-MM-DD}'`).
- **A run without a date fills recent holes.** It loads yesterday, plus either of the two days before it that has raw data but never finished loading. If only an older day fails, yesterday is still published and the workflow then fails. Anything older needs a run with a date.
- **Bad data doesn't stop the pipeline.** A 200 response that isn't a GTFS-realtime feed counts as a failed poll and isn't stored; a stored object that won't unzip or decode is skipped, counted in the log and treated as a missed minute; a malformed trip start date is treated as missing, so the trip is dated by its positions; a static download that isn't a GTFS zip is rejected. A stored schedule zip that is corrupt is logged and skipped, not recorded as loaded, and retried on every run; the days still load, measured against the newest older schedule that is readable (as dbt does, since the skipped version never reaches BigQuery), and if that schedule doesn't match the day's trips the ghost and cancellation shares are withheld. The run then publishes and fails, like a missed day, so it is never silently green. A BigQuery or S3 outage still fails the run outright. To clear the failure, delete the bad `static/version=...` object, or fix it and reload the affected days with `--date`.
- **The daily window reads from midnight on the service date to 6 a.m. the next day**, then keeps only rows for that service date, so late-night trips aren't cut off.
- **A trip counts as seen if it has at least one vehicle position.** Raw positions are only kept in BigQuery for a recent window, so the daily job saves a small permanent `trips_seen` table (one row per trip with any ping), and ghost-bus history stays consistent.
- **Stop distances come from the stops' map positions, not the schedule's `shape_dist_traveled`.** OC Transpo's values are in metres but drift 2-3% from distances measured along the route line, and are 0 for every O-Train stop. Each stop is laid onto the route line instead, so pings and stops use the same ruler.
- **Routes are grouped by route number (`route_short_name`), not `route_id`.** Each route has two ids (for example `10` and `10-376-1`). The O-Train is the routes with `route_type = 0`.
- **The OC Transpo key lives in SSM Parameter Store** (free), set by hand, never in code or Terraform state history.
- **GitHub Actions uses OIDC** on both clouds. There are no long-lived keys in GitHub.
- **No Airflow here.** A daily GitHub Actions schedule is enough for one job a day.

## Incidents

Outages and fixes are logged in [docs/incidents.md](docs/incidents.md).
