# Design

Written 2026-12-03 and revised to match the code. This covers what the project is for, the choices behind it and where it falls short. The measurement rules are in the [README](../README.md#how-we-measure), and setup is in [setup.md](setup.md).

## What it is

A public site that shows how late OC Transpo buses actually run, using OC Transpo's own live vehicle data. The O-Train was in the original plan, but the live feed has had no train positions. The jokes are in the headlines and the numbers are measured. Each metric's definition is on the site's "How we measure" page.

It also needs to cost cents a month, so the data design is driven by free-tier limits.

## Scope

In scope:

- Collect OC Transpo's live vehicle data every minute, continuously.
- Turn it into on-time statistics by route and by hour (and for the O-Train lines, if the feed ever includes them).
- Publish them on a static site that updates daily.

Out of scope: live "where is my bus" tracking (transit apps do that), a mobile app, accounts or notifications, Kafka or any streaming engine, Airflow (a daily GitHub Actions schedule is enough for one job a day), and delay prediction.

## Constraints

- OC Transpo's terms. No City of Ottawa trademark, logo or official mark anywhere, and no suggestion of endorsement, so "OC Transpo" stays out of the domain and the footer says the site is not affiliated. Polling shouldn't strain their servers, and they can revoke the key at any time, which would end the project.
- The data is under the City of Ottawa Open Data licence and needs a free key from OC Transpo's developer portal.
- AWS's Free plan closes when its term ends, so the account is on the Paid plan with a budget alert. Lambda's always-free allowance covers polling every minute.
- BigQuery's sandbox deletes tables after 60 days and allows no DML, so the project uses billing-enabled BigQuery inside the free tier (10 GB storage, 1 TB of queries a month), with a budget alert.
- A surprise bill or an unnoticed gap in the data would both count as failures, so there are budget alerts on both clouds and collector downtime is measured and shown.

## Architecture

Collection on AWS Lambda into S3, modelling in BigQuery with dbt, and a static site on Cloudflare Workers. The alternatives were the same flow entirely on Google Cloud (simpler, but no AWS) and one rented server running Postgres and Airflow (monthly cost and upkeep, and no cloud warehouse). Terraform manages the AWS and Google Cloud resources, Wrangler sets up Cloudflare, and the Lambdas ship as Docker images.

The diagram in the README shows the flow. In short:

1. EventBridge Scheduler runs the collector Lambda every minute. It saves each raw GTFS-realtime response, gzipped, to S3.
2. A second Lambda downloads the static GTFS zip daily and stores a new version whenever it changes.
3. A daily GitHub Actions job parses the previous service day, works out arrivals, loads Parquet partitions into BigQuery, runs `dbt build`, exports the marts to JSON and deploys the site.

## Decisions

- Raw responses are kept unchanged in S3, forever, and the bucket keeps old versions of a file that is overwritten or deleted. A parsing bug can be fixed and past days rebuilt (`dbt build --full-refresh` after reloading with `python -m transit.daily --date ...`). One part can't be redone for days more than 60 days old: finding trips a bus ran under another trip's id. It needs raw positions, which BigQuery deletes after 60 days, even when an old day is reloaded.
- Every static schedule version is kept, so each service day is compared with the schedule in effect that day.
- BigQuery holds arrivals and the static tables for the whole project, but raw positions only for a recent window. That keeps it under 10 GB.
- BigQuery partitions are loaded with `WRITE_TRUNCATE`. Re-running a day replaces it and never doubles it. Rerunning the Daily pipeline workflow with a date also rebuilds the lateness model from that date (`--vars '{rebuild_from: YYYY-MM-DD}'`).
- A run without a date fills recent holes. It loads yesterday, plus either of the two days before it that has raw data but never finished loading. If only an older day fails, yesterday is still published and the workflow then fails. Anything older needs a run with a date.
- The daily window reads from midnight on the service date to 6 a.m. the next day, then keeps only rows for that service date, so late-night trips aren't cut off. Polls are the exception: all of them are kept, under the service date being loaded, so an outage after midnight is known on the first morning. The next day has the same early polls again, and `int_polls` counts each one once, on the date it was made.
- A trip counts as seen if it has at least one vehicle position. Because raw positions are only kept in BigQuery for a recent window, the daily job saves a small permanent `trips_seen` table (one row per trip with any ping), which keeps ghost-bus history consistent. Trips a bus ran under another trip's id are found from raw positions too, so `int_trips_mislabelled` keeps its old days and ignores `--full-refresh`.
- Arrivals are measured from GPS, not predicted. Vehicle positions in the feed carry no stop ID or current stop, so each position is laid onto the trip's route shape and a stop's arrival time is interpolated between the positions either side of it. The alternative, the last trip-update prediction before a stop drops out of the feed, is simpler but is OC Transpo's own estimate rather than a measurement.
- Stop distances come from the stops' map positions, not the schedule's `shape_dist_traveled`. OC Transpo's values are in metres but drift 2-3% from distances measured along the route line, and are 0 for every O-Train stop. Each stop is laid onto the route line instead, so positions and stops use the same ruler.
- Routes are grouped by route number (`route_short_name`), not `route_id`, because each route has two ids (for example `10` and `10-376-1`). The O-Train is the routes with `route_type = 0`.
- Headline numbers are per stop arrival at a timepoint stop, not per trip, and early arrivals count as 0 minutes late so they can't cancel out late ones.
- Ghost buses are reported as their own number and are not counted as on time or late. Where trip updates mark a trip as cancelled and no bus ran it, that is shown separately. A ghost bus can be a tracking gap and not only a missing bus, and the "How we measure" page says so.
- A poll with no buses in it is a gap, not proof that no bus ran. `raw.polls` keeps how many trips each poll named, and `int_polls` compares that with the schedule. Days loaded before the count existed have none, and are taken as they were.
- Gaps in the trip updates feed are tracked separately from vehicle gaps. They never affect uptime or completeness. They only turn a ghost into "can't tell" when they could have hidden its cancellation notice.
- Days with collector gaps are marked incomplete. The site still updates but shows a note, and those days are left out of weekly numbers and the Hall of Shame. The site's JSON carries a `complete` flag per day.
- The large dbt models are incremental. Each run reprocesses only the last few service days and replaces their date partitions, so a late or reprocessed day overwrites cleanly. A change to how ghosts are counted only reaches older days with a full refresh of `ghost_trips_daily`.
- The two big schedule tables are partitioned by the date each version was fetched. Models read only the versions their days use, which can be older than the days. Those dates are looked up first and written into the query, because dbt's 10 GB limit is checked against BigQuery's estimate, and the estimate only drops for dates it can read in the query. Clustering wouldn't help: the estimate ignores it. Tables from before this need [a one-time conversion](schedule-partitions.md).
- Bad data doesn't stop the pipeline. A 200 response that isn't a GTFS-realtime feed counts as a failed poll and isn't stored. A stored object that won't unzip or decode is skipped, counted in the log and treated as a missed minute. A malformed trip start date is treated as missing, so the trip is dated by its positions. A static download that isn't a GTFS zip is rejected. A stored schedule zip that is corrupt, or has a malformed date in its calendar, is logged and skipped, not recorded as loaded, and retried on every run. The days still load, measured against the newest older schedule that is readable (as dbt does, since the skipped version never reaches BigQuery). If that schedule doesn't match the day's trips, the ghost and cancellation shares are withheld. The run then publishes and fails, like a missed day, so it is never silently green. A BigQuery or S3 outage still fails the run outright. To clear the failure, delete the bad `static/version=...` object, or fix it and reload the affected days with `--date`.
- The OC Transpo key lives in SSM Parameter Store (free), set by hand and never in code or Terraform state history.
- GitHub Actions authenticates to both clouds with OIDC, so there are no long-lived keys in GitHub.
- Monitoring: the collector publishes a CloudWatch metric per successful poll, and alarms email through SNS when the Lambda errors or too few polls of either feed succeed over 15 minutes. A failed daily job triggers GitHub's own failure email, and so does a recent day whose numbers look wrong, after the site is updated (README, "Do the numbers look right?"). Outages go in [incidents.md](incidents.md).
- BigQuery cost is tracked by the `pipeline_cost` model, which records bytes billed per day.

## Limits

- Arrival accuracy depends on how often the feed updates, and stops passed during a long gap in positions get no arrival (details in the README).
- The 80% schedule-match threshold for publishing ghost-bus and cancellation shares was picked before any real arrivals existed and should be rechecked on the first real days of data. See [feed-findings.md](feed-findings.md).
- Nothing here can detect GitHub's scheduler being down altogether, because the pipeline and its freshness check both run on it.
- OC Transpo can revoke the API key at any time, which would end the project.
