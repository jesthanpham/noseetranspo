-- The schedule version in effect on each service day: the newest one fetched on or before it.
-- Days collected before the first snapshot fall back to the earliest version.
with versions as (
    select * from {{ ref('stg_static_versions') }}
),

matched as (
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
    coalesce(m.feed_version, e.feed_version) as feed_version
from {{ ref('int_service_dates') }} as d
left join matched as m using (service_date)
cross join earliest as e
