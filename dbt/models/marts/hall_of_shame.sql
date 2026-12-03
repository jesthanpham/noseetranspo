-- The last 7 complete service days, routes ranked by average minutes late.
with last_days as (
    select service_date
    from {{ ref('int_day_completeness') }}
    where complete
    qualify row_number() over (order by service_date desc) <= 7
),

ranked as (
    select
        route_id,
        any_value(route_short_name) as route_short_name,
        any_value(route_long_name) as route_long_name,
        sum(arrivals) as arrivals,
        safe_divide(sum(avg_min_late * arrivals), sum(arrivals)) as avg_min_late,
        safe_divide(sum(pct_on_time * arrivals), sum(arrivals)) as pct_on_time,
        min(service_date) as from_date,
        max(service_date) as to_date
    from {{ ref('route_daily') }}
    where service_date in (select service_date from last_days)
    group by route_id
    having sum(arrivals) >= {{ var('min_route_arrivals') }}
)

select
    row_number() over (order by avg_min_late desc, route_id) as shame_rank,
    *
from ranked
