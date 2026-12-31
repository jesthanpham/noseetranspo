# Partitioning the schedule tables

`raw.static_stop_times` and `raw.static_trips` hold every schedule version. New projects get them partitioned by `fetched_date`, so a query can skip the versions it doesn't need. A project that was loaded before that has to be converted once, by hand. Nothing breaks until then: the loader and the models see that the column is missing and read every version, as before.

Merge the code, let one Daily pipeline run finish, then convert. Step 4 fails without that run, because it needs tables the new code builds. Converting before merging is safe too, but step 4 still has to wait for that run. In that order the old loader leaves `fetched_date` empty on a new version. The models read rows with an empty date every time, so nothing is lost, only not skipped.

Pick a moment when the Daily pipeline workflow isn't running, so no version is loaded between the copy and the swap. Run the SQL with `bq query --use_legacy_sql=false --location=US`, from top to bottom.

## 1. Copy

```sql
create table raw.static_stop_times_partitioned partition by fetched_date as
select t.*, v.fetched_date
from raw.static_stop_times as t
left join raw.static_versions as v using (feed_version);

create table raw.static_trips_partitioned partition by fetched_date as
select t.*, v.fetched_date
from raw.static_trips as t
left join raw.static_versions as v using (feed_version);
```

## 2. Check

This lists every version. `same` must be true on every row, and `no_date` must be 0. Stop if not.

```sql
with counts as (
    select 'stop_times' as name, feed_version, 1 as before, 0 as after, 0 as no_date from raw.static_stop_times
    union all
    select 'stop_times', feed_version, 0, 1, if(fetched_date is null, 1, 0) from raw.static_stop_times_partitioned
    union all
    select 'trips', feed_version, 1, 0, 0 from raw.static_trips
    union all
    select 'trips', feed_version, 0, 1, if(fetched_date is null, 1, 0) from raw.static_trips_partitioned
)
select name, feed_version, sum(before) as rows_before, sum(after) as rows_after, sum(before) = sum(after) as same, sum(no_date) as no_date
from counts
group by name, feed_version
order by name, feed_version;
```

## 3. Swap

The old tables are kept under another name.

```sql
alter table raw.static_stop_times rename to static_stop_times_unpartitioned;
alter table raw.static_stop_times_partitioned rename to static_stop_times;
alter table raw.static_trips rename to static_trips_unpartitioned;
alter table raw.static_trips_partitioned rename to static_trips;
```

## 4. Rebuild two models

This needs one finished Daily pipeline run on the new code. Before that it stops with `Name feed not found`, and the old `ghost_trips_daily` stays as it was.

`int_scheduled_timepoints` and `ghost_trips_daily` used to be plain tables. An incremental run updates them correctly but can't partition them, so rebuild them once:

```bash
cd dbt && BQ_PROJECT=<project> uvx --from 'dbt-core==1.12.8' --with 'dbt-bigquery==1.12.5' \
  dbt run --profiles-dir . --full-refresh --select stg_stop_times stg_trips int_scheduled_timepoints ghost_trips_daily
```

Then run the Daily pipeline workflow, or wait for the next one. After a week without trouble, drop the two `_unpartitioned` tables.

## Going back

Swap the names back:

```sql
alter table raw.static_stop_times rename to static_stop_times_partitioned;
alter table raw.static_stop_times_unpartitioned rename to static_stop_times;
alter table raw.static_trips rename to static_trips_partitioned;
alter table raw.static_trips_unpartitioned rename to static_trips;
```

If a schedule version was loaded since the swap, copy it over too:

```sql
insert into raw.static_stop_times
select * except (fetched_date) from raw.static_stop_times_partitioned
where feed_version not in (select feed_version from raw.static_stop_times);

insert into raw.static_trips
select * except (fetched_date) from raw.static_trips_partitioned
where feed_version not in (select feed_version from raw.static_trips);
```

## Limits

A first build or a full refresh of `int_scheduled_timepoints` still reads every version, about 230 MB each. That passes the 10 GB limit in `dbt/profiles.yml` at around 40 versions. After that, raise the limit for that one run.
