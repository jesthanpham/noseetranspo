# Design: Ottawa Transit Reliability Pipeline ("Is the bus late again?")

Written 2026-12-03. Status: draft for the user's approval. Nothing is built yet.

## Intent

A public, funny website that shows how late OC Transpo buses and O-Train lines actually run. Every number comes from months of OC Transpo's own live data. It does two jobs:

1. **Resume.** It is one of the three data engineering projects in the user's 3 + 3 lineup (see `reports/Intern posting sample - 3 data + 3 software lineup.md`). It fills the gaps Fighterprints leaves: AWS, a cloud warehouse, Terraform and Docker. It must get through ATS keyword screens and a recruiter's ten-second skim.
2. **Something Ottawa people share.** The joke gets attention and the real numbers back it up. Visitor counts become a measured resume number.

## Goals

- Collect OC Transpo live vehicle data every minute, continuously, for months.
- Turn it into on-time statistics by route, by hour and for the O-Train lines.
- Publish those statistics on a static public site that updates daily.
- Produce measured resume numbers: rows collected, months covered, collector uptime, number of data-quality tests, site visitors.
- Keep the cost to cents a month.

## Non-goals

- Live "where is my bus" tracking. Transit apps already do it.
- A mobile app, user accounts or notifications.
- Kafka or a streaming engine. Kafka appears in 0% of the sampled DE postings.
- Airflow. The Wikipedia project covers it.
- Delay prediction or any ML.

## Anti-goals (the project fails if any of these happen, even if it works)

- **A published number that is wrong or made up.** The joke is in the headline wording, never in the numbers. Each metric's definition is shown on the site.
- **Breaking OC Transpo's terms** (read 2026-12-03, `octranspo.com/.../developers/dev-terms`):
  - No City of Ottawa trademark, logo or official mark anywhere (clause 9). Keep "OC Transpo" out of the domain.
  - No suggestion of endorsement (clause 8). The footer says "Not affiliated with the City of Ottawa or OC Transpo."
  - Polling must not strain their servers. Best practices say cache static data. They can revoke the key "for any reason", which would end the project.
- **A surprise cloud bill.** Budget alerts are required on both clouds.
- **A gap in the data that nobody notices.** Collector downtime is measured and shown.

## Constraints

- **OC Transpo data:** a free key from their Azure developer portal. Data is licensed under the City of Ottawa Open Data Terms (use, modify and redistribute for any lawful purpose). The feeds are GTFS static plus GTFS-realtime. The exact realtime feeds and fields are only visible after signing up (the user does this).
- **AWS:** new accounts get a credit-based Free plan that closes when its term ends. Lambda's always-free allowance is 1M requests and 400,000 GB-seconds a month; polling every minute is about 43,000 requests. S3 is not always-free but costs cents at this size. To run for months, switch to the Paid plan with a budget alert of about $1 a month.
- **BigQuery:** the sandbox is ruled out. It deletes tables after 60 days and allows no DML or streaming. Use billing-enabled BigQuery inside the free tier (10 GB storage, 1 TB queries a month) with a budget alert. The 10 GB limit shapes what lives in BigQuery (see Data storage).
- **User conventions:** tests, CI, a plain-English README, measured numbers only (placeholders stay `[N]` until measured).
- **The user creates every account** (OC Transpo key, AWS, Google Cloud, Cloudflare, domain registrar). The builder never creates accounts or enters payment details.

## Approaches considered

| | Approach | Trade-off |
|---|---|---|
| **A (picked)** | Collect on AWS Lambda into S3. Model in BigQuery with dbt. Static site on Cloudflare Pages. | Covers AWS + a cloud warehouse + dbt. Two cloud accounts to manage. |
| B | The same flow entirely on Google Cloud. | One account, simpler, but drops AWS (28% of DE postings). |
| C | One rented server running Postgres, Airflow and the collector. | Monthly cost, ops burden, and no cloud warehouse, which is the main gap. Rejected. |

The user picked A. After an ATS review the user also approved adding **Terraform** (21% of DE postings) and **Docker** (Lambda shipped as a container image). Snowflake (34%) was considered and dropped because it has no lasting free tier.

## Architecture

```
EventBridge Scheduler (every 60 s)
        │
        ▼
Lambda "collector" (Python, container image in ECR)
   ├─ fetch GTFS-realtime feed(s) with key from SSM Parameter Store
   └─ write raw protobuf, gzipped → s3://<bucket>/raw/feed=<name>/dt=YYYY-MM-DD/hour=HH/<ts>.pb.gz

Lambda "static-snapshot" (daily)
   └─ download GTFS static zip; store only when its hash changes → s3://<bucket>/static/<version>/

GitHub Actions, daily (≈ 04:00 Ottawa)
   1. Python job: parse yesterday's raw files → dedupe → infer stop arrivals → Parquet
   2. Load Parquet + any new static GTFS version into BigQuery (load jobs)
   3. dbt build (models + tests) in BigQuery
   4. Export mart tables to JSON → build static site → deploy to Cloudflare Pages
```

## Components

### Collector
- Python Lambda, packaged as a Docker image. Runs every 60 seconds.
- Saves the raw feed response unchanged, so any bug in later parsing can be fixed by reprocessing.
- Each run logs success or failure. A missed minute counts against measured uptime.
- **Feeds (my call):** collect vehicle positions **and** trip updates from day one, if the portal offers both. Ghost-bus and cancellation history can't be backfilled later. Service alerts are optional.
- **Polling rate:** 60 seconds unless the portal's published limits require slower. Two feeds every minute is about 86,000 calls a month. Read the limits before deploying.
- Builder's call: retry and timeout settings.

### Monitoring and alerting
- The collector publishes a CloudWatch metric for each successful poll.
- CloudWatch alarms email the user through SNS when:
  - the collector Lambda errors, or
  - fewer polls than expected succeed over 15 minutes.
- If the daily GitHub Actions job fails, GitHub's built-in failure email alerts the user.
- Keep a short incident log in the repo (`docs/incidents.md`) with what broke, when, how long and the fix. Outage time and time to fix are interview material, and they feed the uptime number.
- Builder's call: exact alarm thresholds, within CloudWatch's free tier.

### Static schedule snapshots
- GTFS static changes a few times a year. Each observation must be compared with the schedule that was in effect **on that service day**, so every version is kept.

### Daily transform (Python)
- Parse protobuf, drop exact duplicate pings, and turn vehicle positions into **stop arrival events**: when a given trip reached a given stop.
- **Lateness method (my call, open to change):** observed arrival time at each timepoint stop minus scheduled arrival from GTFS static. Builder decides the details of inferring arrival from positions (for example `current_status = STOPPED_AT`, or nearest approach within a distance threshold). Write the chosen rule down in the README.
- Unit-tested against recorded feed fixtures.

### Data storage
- **S3 holds all raw data, forever** (cents a month).
- **BigQuery holds:** stop-arrival events (small, kept for the whole project), static schedule tables, and parsed positions only for a recent window (builder sets the length after measuring daily size). This keeps BigQuery under 10 GB.
- Tables are partitioned by service date.

### dbt models (BigQuery)
- `staging`: arrivals, static schedule tables.
- `intermediate`: arrivals joined to scheduled times, giving lateness per stop event.
- `marts`:
  - `network_daily`: average minutes late, % on time
  - `route_daily` and `route_weekly`: feeds the Hall of Shame
  - `route_hour`: lateness by hour of day
  - `otrain_daily`: Lines 1, 2 and 4
  - `collector_health`: minutes polled vs expected, gaps
- **On-time definition (my call):** arrived between 1 minute early and 5 minutes late. Shown on the site.
- **Unit of measure (my call):** every headline number is per **stop arrival at a timepoint stop**, not per trip. "% on time" is the share of timepoint arrivals that were on time. "Average minutes late" counts early arrivals as 0, so early buses can't cancel out late ones. The site's wording matches: "[N]% of bus arrivals were on time".
- **Ghost buses (my call):** a scheduled trip that never shows up in the feed is not counted as on time or late. It is reported as its own number: "[N]% of scheduled trips never showed up". This keeps the on-time numbers honest, and a ghost-bus count belongs with the joke. Where trip updates mark a trip as cancelled, that is shown separately from "no data". The "How we measure" page says a ghost bus can be a tracking gap, not just a cancellation.
- **O-Train (my call):** if the static GTFS gives the O-Train lines fixed times, use the same lateness method. If it gives "every N minutes" frequencies, measure **gaps between trains** against the scheduled frequency instead, with its own definition on the site. If the trains aren't in the realtime feed at all, drop the O-Train panel. Check this as soon as the key exists.
- **Bad data days (my call):** if collector gaps for a service day exceed 30 minutes in total, or any gap over 10 minutes falls in rush hour (7–9 and 15–18), the day is marked **incomplete**. The site still updates, but shows a "data incomplete" note for that day. Incomplete days are left out of weekly numbers and the Hall of Shame. The site's JSON carries a `complete` flag per day.
- **Incremental models:** the large models (arrivals, lateness per stop event) are dbt **incremental** models. Each run processes only new service days and replaces their date partitions (`insert_overwrite`), so a late-arriving or reprocessed day overwrites cleanly. A full rebuild from S3 must still work (`--full-refresh`), so parsing bugs can be fixed retroactively.
- **Cost tracking:** a `pipeline_cost` mart records bytes billed per day from BigQuery's `INFORMATION_SCHEMA.JOBS`. The README records the actual monthly AWS and Google Cloud bill. That gives the "$[N]/month" resume number.
- **Data-quality tests:** dbt `unique` / `not_null` / `relationships`, freshness (yesterday's data loaded), accepted ranges (lateness within sane bounds), and a custom test that fails when collector gaps exceed a threshold. The test count is a resume number.

### Site
- Static site on Cloudflare Pages (free), rebuilt daily from exported JSON. Builder picks the framework (plain HTML/JS or Astro).
- First page (approved sketch):

```
        IS THE BUS LATE AGAIN?
   Yesterday, the average bus was  [N] min late
   [N]% of bus arrivals were on time

   Hall of Shame (this week)       O-Train
   1. Route [X] — [N] min late     Line 1: [N]% on time
   ...                             ...
   [Look up your route ▾]
   Data: OC Transpo open data. Not affiliated with the City
   of Ottawa or OC Transpo. Updated daily.  How we measure →
```
- A "How we measure" page: the on-time definition, the lateness method and collector uptime.
- Visitor counts from Cloudflare Web Analytics (free, no cookies).
- **Findings write-ups:** a `/findings` section with short posts, for example "What [N] weeks of data says about Route [X]".
  - The first post goes up after about 6–8 weeks of complete data.
  - The user shares it on r/ottawa and may pitch it to local news.
  - Every number in a post follows the same rules as the site: measured, defined and linked to "How we measure".
  - Page views per post, Reddit engagement and any press mention are recorded in the README as measured reach.
  - The user writes or approves each post. The builder supplies the queries and charts.
- Domain: a `.ca` name without "OC Transpo" in it (example: `isthebuslateagain.ca`). The user picks and buys it. Until then, use the `*.pages.dev` address.

### Infrastructure as code
- Terraform for: S3 bucket, ECR repo, both Lambdas, EventBridge schedules, IAM roles, SSM parameter (value set by hand, never in code), CloudWatch alarms and SNS topic, AWS budget alert, BigQuery datasets, Google service account, GCP budget alert.
- Builder's call: where Terraform state lives (an S3 backend is the obvious choice).

### CI/CD (GitHub Actions)
- On pull request: `ruff`, `pytest`, `terraform fmt` + `validate`, dbt compile.
- On merge to main: build and push the collector image, update the Lambda, `terraform apply`.
- Daily scheduled job: the transform, load, dbt build and site deploy above.
- Cloud credentials through GitHub OIDC (no long-lived keys) where possible. Builder's call.

## Build order

The data's value grows with time, and Summer 2027 recruiting runs from roughly September 2026 to January 2027. **Target: the collector live by 2026-12-10**, then build the rest while it collects. The resume line goes on as soon as there are a few weeks of data ("[N] weeks, [N]M positions") and is updated as the numbers grow. If the API key isn't ready, start with the parts that don't need it (Terraform, budget alerts, repo, CI) and deploy the collector the day the key arrives.

1. Collector + S3 + Terraform + budget alerts + CloudWatch alarms, deployed. Data starts accumulating.
2. Static snapshots.
3. Daily transform and BigQuery load.
4. dbt models (incremental), tests and cost tracking.
5. Site and deploy.
6. README with architecture diagram, "How we measure", measured resume numbers.
7. First findings post, after about 6–8 weeks of complete data.

## Resume bullets (placeholders until measured)

**Ottawa Transit Reliability Pipeline** | isthebuslateagain.ca (name not final)
- Built a serverless **ETL pipeline** (**Python, AWS Lambda, S3, Docker**) collecting [N]M OC Transpo vehicle positions over [N] months at [N]% uptime, with **CloudWatch** alerting.
- Modelled on-time performance in **BigQuery** with **dbt** **incremental models** and **SQL**; [N] **data-quality** tests catch feed gaps and duplicates; runs for $[N]/month.
- Deployed infrastructure with **Terraform** and **CI/CD (GitHub Actions)**; public site and findings write-up reached [N] visitors.

## Left to the builder

The repo name and layout, the site framework, Lambda memory and timeout, the arrival-inference rule details, the length of the BigQuery positions window, the Terraform state location, and the CI details. Every choice is written down in the README.

## User actions (not the builder's)

**Most urgent:** sign up for the OC Transpo API key, since the collector can't start without it. Create the AWS, Google Cloud and Cloudflare accounts with billing and budget alerts. Pick and buy the domain.
