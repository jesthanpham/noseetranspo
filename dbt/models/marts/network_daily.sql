with lateness as (
    select
        service_date,
        count(*) as arrivals,
        avg(late_min) as avg_min_late,
        safe_divide(countif(on_time), count(*)) as pct_on_time
    from {{ ref('int_stop_lateness') }}
    group by service_date
)

select
    l.service_date,
    l.arrivals,
    l.avg_min_late,
    l.pct_on_time,
    g.scheduled_trips,
    g.ghost_trips,
    g.ghost_pct,
    g.canceled_trips,
    g.canceled_pct,
    coalesce(c.complete, false) as complete
from lateness as l
left join {{ ref('ghost_trips_daily') }} as g using (service_date)
left join {{ ref('int_day_completeness') }} as c using (service_date)
