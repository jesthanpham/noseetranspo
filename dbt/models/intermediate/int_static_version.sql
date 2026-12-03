-- The schedule version in effect on each service day: the newest version, fetched on or before the
-- day, whose calendar covers it. GTFS zips are often published before they take effect, so a new
-- version whose calendar starts later must not replace the old one early.
-- Falls back to the newest version fetched on or before the day, then to the earliest version.
with versions as (
    select * from {{ ref('stg_static_versions') }}
),

coverage as (
    select feed_version, start_date as from_date, end_date as to_date from {{ ref('stg_calendar') }}
    union all
    select feed_version, service_date, service_date from {{ ref('stg_calendar_dates') }} where exception_type = 1
),

covering as (
    select
        d.service_date,
        array_agg(v.feed_version order by v.fetched_date desc, v.feed_version desc limit 1)[offset(0)] as feed_version
    from {{ ref('int_service_dates') }} as d
    inner join versions as v on v.fetched_date <= d.service_date
    where exists (
        select 1 from coverage as c
        where c.feed_version = v.feed_version and d.service_date between c.from_date and c.to_date
    )
    group by d.service_date
),

fetched_before as (
    select
        d.service_date,
        array_agg(v.feed_version order by v.fetched_date desc, v.feed_version desc limit 1)[offset(0)] as feed_version
    from {{ ref('int_service_dates') }} as d
    inner join versions as v on v.fetched_date <= d.service_date
    group by d.service_date
),

earliest as (
    select feed_version from versions order by fetched_date, feed_version limit 1
)

select
    d.service_date,
    coalesce(c.feed_version, f.feed_version, e.feed_version) as feed_version
from {{ ref('int_service_dates') }} as d
left join covering as c using (service_date)
left join fetched_before as f using (service_date)
cross join earliest as e
