with routes as (
    -- Names from the newest schedule version. A route has several route_ids, so go by the number.
    select route_short_name, route_long_name
    from {{ ref('stg_routes') }}
    where route_short_name is not null
    qualify row_number() over (partition by route_short_name order by feed_version desc, route_id) = 1
)

select
    l.service_date,
    l.route_short_name,
    r.route_long_name,
    any_value(l.route_type) as route_type,
    count(*) as arrivals,
    avg(l.late_min) as avg_min_late,
    safe_divide(countif(l.on_time), count(*)) as pct_on_time,
    coalesce(any_value(c.complete), false) as complete
from {{ ref('int_stop_lateness') }} as l
left join routes as r using (route_short_name)
left join {{ ref('int_day_completeness') }} as c using (service_date)
group by l.service_date, l.route_short_name, r.route_long_name
