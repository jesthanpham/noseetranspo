with routes as (
    -- Route names from the newest schedule version.
    select route_id, route_short_name, route_long_name
    from {{ ref('stg_routes') }}
    qualify row_number() over (partition by route_id order by feed_version desc) = 1
)

select
    l.service_date,
    l.route_id,
    r.route_short_name,
    r.route_long_name,
    count(*) as arrivals,
    avg(l.late_min) as avg_min_late,
    safe_divide(countif(l.on_time), count(*)) as pct_on_time,
    coalesce(any_value(c.complete), false) as complete
from {{ ref('int_stop_lateness') }} as l
left join routes as r using (route_id)
left join {{ ref('int_day_completeness') }} as c using (service_date)
group by l.service_date, l.route_id, r.route_short_name, r.route_long_name
