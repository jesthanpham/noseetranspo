-- The last 7 complete service days, routes ranked by average minutes late.
with last_days as (
    select service_date
    from {{ ref('int_day_completeness') }}
    where complete
    qualify row_number() over (order by service_date desc) <= 7
),

ranked as (
    -- Columns are qualified with r.: in HAVING, BigQuery would read a bare "arrivals" as the
    -- sum(arrivals) alias, making an aggregate of an aggregate.
    select
        r.route_short_name,
        any_value(r.route_long_name) as route_long_name,
        sum(r.arrivals) as arrivals,
        safe_divide(sum(r.avg_min_late * r.arrivals), sum(r.arrivals)) as avg_min_late,
        safe_divide(sum(r.pct_on_time * r.arrivals), sum(r.arrivals)) as pct_on_time,
        min(r.service_date) as from_date,
        max(r.service_date) as to_date
    from {{ ref('route_daily') }} as r
    where r.service_date in (select service_date from last_days)
    group by r.route_short_name
    having sum(r.arrivals) >= {{ var('min_route_arrivals') }}
)

select
    row_number() over (order by avg_min_late desc, route_short_name) as shame_rank,
    *
from ranked
