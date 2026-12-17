-- Lateness by scheduled hour of day, over the last 28 complete service days.
with last_days as (
    select service_date
    from {{ ref('int_day_completeness') }}
    where complete
    qualify row_number() over (order by service_date desc) <= 28
)

select
    route_short_name,
    scheduled_hour,
    count(*) as arrivals,
    avg(late_min) as avg_min_late,
    safe_divide(countif(on_time), count(*)) as pct_on_time
from {{ ref('int_stop_lateness') }}
where service_date in (select service_date from last_days)
group by route_short_name, scheduled_hour
