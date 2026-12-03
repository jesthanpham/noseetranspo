-- BigQuery bytes billed per day for this project, with an on-demand cost estimate.
-- The first 1 TiB each month is free, so the real bill is usually $0. Needs the
-- bigquery.jobs.listAll permission (roles/bigquery.resourceViewer).
select
    date(creation_time, 'America/Toronto') as day,
    count(*) as jobs,
    sum(total_bytes_billed) as bytes_billed,
    sum(total_bytes_billed) / pow(1024, 4) * {{ var('usd_per_tib') }} as on_demand_usd_estimate
from `region-{{ var('bq_region') }}`.INFORMATION_SCHEMA.JOBS_BY_PROJECT
where job_type = 'QUERY'
    and creation_time >= timestamp_sub(current_timestamp(), interval 180 day)
group by day
