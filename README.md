# NoSeeTranspo

*Is the bus late again?*

Live: https://noseetranspo.benzpham.com [![CI](https://github.com/jesthanpham/noseetranspo/actions/workflows/ci.yml/badge.svg)](https://github.com/jesthanpham/noseetranspo/actions/workflows/ci.yml)

[![The NoSeeTranspo home page: 2.4 min late in large type beside a map of Ottawa's bus routes, with dots coloured by how late each route runs](docs/img/site.png)](https://noseetranspo.benzpham.com)

[![The /ops page for route 6 at midday: a chart with one row per segment showing scheduled runtime, observed median and 85th percentile, and a table of the same figures; Beechwood / Mackay to Rideau A runs 3.1 min over schedule](docs/img/ops.png)](https://noseetranspo.benzpham.com/ops)

*The runtimes page, `/ops`, on a preview of three weekdays: Dec 18, 22 and 23, 2026. The last two fall in the school break, which the live page leaves out.*

![Power BI report with three bar charts of average minutes late: by hour, peaking at 3.6 at 2 p.m.; by route, with route 7 the latest busy route at 5.6; and by day, highest on Dec 20 at 5.0](docs/img/power-bi-delays.png)

*Power BI report on the site's data: 12 full days from Dec 18 to 30, 2026. Dec 21 is left out because its data was incomplete.*

![Databricks SQL dashboard with three charts of average minutes late: by route, with route 7 the latest at about 6; by hour, peaking at about 3.9 at 2 p.m.; and by day, highest on Dec 20 at about 5](docs/img/databricks-delays.png)

*An earlier Databricks SQL dashboard: 8 full days from Dec 18 to 26, 2026, also without Dec 21. It covers fewer days, so its averages differ from the Power BI report.*

A public site that shows how late Ottawa's buses actually run. A small AWS Lambda saves OC
 Transpo's live vehicle feed every minute. Once a day, a batch job compares where vehicles actually were with the published schedule, and the site shows the results. The jokes are in the headlines. The numbers are measured.

Not affiliated with the City of Ottawa or OC Transpo. Uses OC Transpo open data under the City of Ottawa Open Data licence.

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

- Collector (`src/transit/collector.py`): polls each GTFS-realtime feed every minute and saves the raw response to S3. A failed poll writes nothing and counts as a `PollFailed` metric. A feed whose own timestamp is more than 3 minutes old (or missing) is still saved but also counts as `PollFailed`, so the polls-low alarms catch a feed stuck on an old snapshot. So does one with no trips in it: even at 3 a.m. the real feeds have at least 10.
- Snapshot (`src/transit/snapshot.py`): downloads the static schedule daily and keeps a new version whenever it changes, so each day is compared with the schedule in effect that day.
- Daily batch (`src/transit/daily.py`, `arrivals.py`, `bq.py`): parses one service day of raw files, works out when each trip reached each stop from its GPS positions along the route shape, and loads date partitions into BigQuery. It also loads recent days an earlier run missed.
- Models (`dbt/`): lateness per stop arrival and ghost buses (incremental), collector completeness, the marts the site reads, and BigQuery cost tracking.
- Site (`site/`, `src/transit/export.py`): one plain HTML page reading exported JSON, with a map drawn from OC Transpo's route shapes (`site/assets/shapes.json`). Bus positions on the map are illustrative; the lateness numbers are real.
- Runtimes page (`site/ops.html`, `dbt/models/ops`): `/ops` shows scheduled and observed running time by segment and time band, schedule adherence and feed health for routes 6, 7, 11 and 88. Its models and tests are tagged `ops` and run in their own step after the home page's, so a failed ops build can't stop it from publishing. A parse error in one of their files still can, because dbt reads every file first; CI runs `dbt parse` to catch that. If that step is broken for more than 3 days, days go missing from the page: run the Daily pipeline workflow by hand with the first missing date. Holidays and school breaks are left out of its weekdays; the list is `ops_excluded_days` in `dbt/dbt_project.yml` and ends with 2027.
- Link preview (`site/og.html`, `scripts/make_og.py`): the picture shown when the site is shared. The picture is kept in git; rerun the script after changing the card.
- Votes and comments (`worker/`): a small Cloudflare Worker and a D1 (SQLite) database behind `/api/*`. Anonymous, rate limited, filtered, with reporting. The same Worker answers shared route links (`/r/7`) with that route's own title and description, so the preview names the route. The home page itself stays a static file. See `worker/README.md`.
- Infrastructure (`infra/aws`, `infra/gcp`): Terraform for the AWS and Google Cloud resources, alarms and budgets included. The Cloudflare Worker and its database are set up with Wrangler, Cloudflare's own tool.
- CI/CD (`.github/workflows`): every PR gets lint, tests, dbt SQL tests on DuckDB, dbt parse, Terraform validate and a Docker build. On `main`, Lambda deploys run only after lint and tests pass, and the daily pipeline runs.

The reasons behind these choices are in [docs/design.md](docs/design.md).

## How we measure

- **On time:** arrived between 1 minute early and 5 minutes late, at a timepoint stop (a stop with an exact scheduled time). A trip's first and last stops aren't counted. Vehicles wait at the first one before leaving, so an "arrival" there would always look early. The feed often drops a bus just before its last one, more often when it's running late, so the last stops that do get a time lean early.
- **Average minutes late:** early arrivals count as 0, so they can't cancel out late ones. The numbers cover buses only: the live feed has had no O-Train positions since collection started, so the trains can't be timed. The O-Train models stay in place in case the feed adds them.
- **When a vehicle "arrived":** OC Transpo's feed gives each vehicle's GPS position every minute but not which stop it is at. So each position is laid onto the trip's route line, and a stop's arrival time is interpolated from the last position before the stop and the first at or after it, assuming steady speed between them (`method = interpolated`). If those two positions are more than 3 minutes apart, or one is missing, that stop gets no arrival. Accuracy depends on how often the feed updates: a vehicle that stopped between two pings can be off by up to about a minute, and stops passed during a long gap are left out, not guessed. Positions more than 100 m from the route are ignored, and so are small backward jumps. If a position lands well behind the one before it but fits the one before that, the earlier one was a one-off GPS jump ahead and is thrown away. If two vehicles report the same trip (a replacement, say), each is followed separately and the earliest arrival at each stop counts.
- **Buses that went missing:** scheduled trips no bus ran. They are either cancelled (OC Transpo sent a notice) or ghosts (no notice, no trace). OC Transpo often cancels a trip and then finds a bus for it, so a cancelled trip counts as run if a bus was timed at half of its stops or more (half of the part we watched, if a collector gap hid some of it), or drove it under another trip's label (next point).
- **Ghost bus:** a scheduled trip with no vehicle positions at all that day and no cancellation notice. The feed sometimes has a bus under the wrong trip, so a trip also counts as run if a bus from the same block (the chain of trips one bus is planned to do) passed 80% of its stops in the right direction at that time ([how this was found](docs/feed-findings.md)). When OC Transpo publishes a new schedule, some buses keep sending trip ids from the old one, so the daily job first swaps those for today's ids, using the route and start time the feed sends with them. A trip we saw but couldn't time at some stops is not a ghost. That leaves a blind spot: a bus that signs on to a trip and never drives it counts as having run it. Only bus trips are counted, because trains never appear in the live feed and every one would look like a ghost. Ghost buses are reported on their own, not counted as on time or late, and announced cancellations are counted separately. If a collector gap touched the scheduled time of an unseen or cancelled trip and left less than 20 minutes of it watched, the trip is counted as "can't tell", not as a ghost or a cancellation ([how 20 minutes was picked](docs/feed-findings.md)). Cancellation notices come from a second feed, trip updates. If we watched that feed for less than 30 minutes, from 30 minutes before an unseen trip to 13 minutes after it, a notice could have been missed, so that trip is also "can't tell" ([how that was picked](docs/feed-findings.md)). Gaps in trip updates change nothing else. These numbers are published only for days where gaps hid at most 10% of trips, and at least 80% of arrivals at scheduled timepoints and 80% of the trips we saw matched the schedule. The site adds up the last 7 full days that pass.
- **Incomplete day:** collector gaps total more than 30 minutes, or any single gap over 10 minutes overlaps rush hour (7-9 a.m., 3-6 p.m.). A poll only counts if the feed itself was updated within 3 minutes, so a feed stuck on old data counts as a gap. So does a feed with under a quarter of the buses the schedule has out at that minute, unless fewer than 5 are due. A smaller drop isn't caught. Days with no polls at all still appear, as incomplete. Incomplete days are left out of averages and rankings (the site calls them partial days).
- **Service day:** a trip counts toward the day it started, even when it runs past midnight.

The site's "How we measure" page has the same rules in plainer words.

## Running it locally

```bash
uv sync --all-extras
uv run pytest
```

The dbt models' SQL logic is tested offline: the tests translate it to DuckDB and run it on small hand-written days. This can't catch errors only BigQuery raises. The tools aren't project dependencies, so plain `pytest` skips these tests. To run them:

```bash
DBT_SQL_TESTS=required uv run --with duckdb==2.0.1 --with sqlglot==30.41.0 --with jinja2==3.1.6 --with pyyaml==6.0.4 pytest -q tests/dbt
```

dbt runs through `uvx` in its own environment, because dbt-bigquery's protobuf pin conflicts with `gtfs-realtime-bindings`.

```bash
cd dbt && BQ_PROJECT=any uvx --from 'dbt-core==1.12.8' --with 'dbt-bigquery==1.12.5' dbt parse --profiles-dir .
```

To look at the site:

```bash
cp .dev.vars.example .dev.vars
npx --yes wrangler@4 d1 migrations apply DB --local
npx --yes wrangler@4 dev --local --port 8788
```

That serves the page and the votes and comments API from a local database. To preview it with sample numbers, copy `tests/fixtures/site-sample/data` to `site/data` first. `site/data` is git-ignored and is never published with sample numbers.

## Setting it up

See [docs/setup.md](docs/setup.md). The order matters: the collector goes live first, because every day it isn't running is history the site can never get back.

## Is the site still updating?

The `Site freshness check` workflow is scheduled daily for 14:43 UTC (09:43 or 10:43 Toronto), about three and a half hours after the pipeline's scheduled start. GitHub can start scheduled runs hours late. It runs `scripts/check_site_fresh.py`, which reads the live `/data/summary.json` and fails if `latest.service_date` is more than one day before today's date in Toronto, or if the file is missing, unreachable or malformed. A healthy site is one day behind (the pipeline publishes yesterday), so two days means that day's run did not publish. A failed scheduled workflow emails the repository owner. It uses no secrets and read-only permissions, and can also be run by hand from the Actions tab.

It runs on the same GitHub scheduler as the pipeline, so it can't notice that scheduler being down altogether: then neither runs and no email is sent. It does catch a pipeline that fails silently, a dropped pipeline run, and a site that stops publishing.

## Do the numbers look right?

After the site is updated, the last step of the daily pipeline checks the last 3 days and fails the run if one looks wrong, so GitHub emails. It doesn't hold the site back, because a day can look wrong and be real (a snowstorm, say). The checks are in `dbt/tests`:

- `assert_no_jump_in_missing_buses`: the share of trips with no trace is more than 3 times the usual, and at least 1 point above it.
- `assert_buses_match_their_trips_route`: 5 or more buses are credited with a trip on a route other than the one the feed says they're on.
- `assert_lateness_sane`: an arrival is more than 3 hours off its schedule.

The same step also fails while a stored schedule has a malformed calendar date, which would drop that service's trips.

All three checks above flagged 2026-12-24 as it was first loaded, when a schedule change made buses that ran look missing. None flags it since it was reloaded with the fix, and none flags another day from Dec 17 to 26. They catch sudden problems. A small error spread over many days can still get through. The same day can email up to 3 days in a row.

## Cost

It is designed to cost cents a month. Lambda stays inside its always-free allowance: one collector invocation a minute polls every feed, about 43,200 invocations a month plus one snapshot a day, against 1 million free requests. Even if every run lasted the full 30-second timeout at 256 MB, that is about 324,000 GB-seconds against 400,000 free. S3 is expected to hold a few GB, and BigQuery stays inside its free 10 GB of storage and 1 TB of queries per month. Budgets on both clouds email at the first sign of spend, and dbt's `pipeline_cost` model tracks BigQuery bytes billed per day.

In its first 7 days (Dec 17 to 23, 2026), the collector captured 98.6% of minutes. `dbt build` runs 45 data tests on every load.

Before the build, `dbt source freshness` stops the run if no arrival is newer than 48 hours, and warns after 24. A run that reloads a given date skips it.

Outages and fixes are logged in [docs/incidents.md](docs/incidents.md). Notes on what the real OC Transpo feeds contain are in [docs/feed-findings.md](docs/feed-findings.md).

Licence: the code is [MIT licensed](LICENSE). The transit data belongs to the City of Ottawa and is used under its Open Data licence.
