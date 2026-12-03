-- Calendar weeks (Monday start), complete days only. Used by findings write-ups.
select
    date_trunc(service_date, week(monday)) as week_start,
    route_id,
    any_value(route_short_name) as route_short_name,
    count(distinct service_date) as days,
    sum(arrivals) as arrivals,
    safe_divide(sum(avg_min_late * arrivals), sum(arrivals)) as avg_min_late,
    safe_divide(sum(pct_on_time * arrivals), sum(arrivals)) as pct_on_time
from {{ ref('route_daily') }}
where complete
group by week_start, route_id
