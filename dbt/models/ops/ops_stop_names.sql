-- The name of every stop on the page, from the newest schedule version in the weekday window that has it.
with versions as (
    select distinct t.feed_version, v.fetched_date
    from {{ ref('ops_trips_daily') }} as t
    inner join {{ ref('ops_weekday_window') }} as w on w.service_date = t.service_date
    inner join {{ ref('stg_static_versions') }} as v on v.feed_version = t.feed_version
    where {{ in_ops_range('t.service_date') }}
)

select
    s.stop_id,
    array_agg(s.stop_name order by v.fetched_date desc, v.feed_version desc limit 1)[offset(0)] as stop_name
from {{ ref('stg_stops') }} as s
inner join versions as v on v.feed_version = s.feed_version
where s.stop_name is not null
    and s.stop_id in (select stop_id from {{ ref('ops_patterns') }})
group by s.stop_id
