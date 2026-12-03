-- Whole-network numbers per service day. Ghost and cancellation shares are published only for
-- days that are complete and whose arrivals mostly matched the schedule; otherwise a collector gap
-- or a schedule mismatch would look like buses that never showed up.
with lateness as (
    select
        service_date,
        count(*) as arrivals,
        avg(late_min) as avg_min_late,
        safe_divide(countif(on_time), count(*)) as pct_on_time
    from {{ ref('int_stop_lateness') }}
    group by service_date
),

match_rate as (
    select
        a.service_date,
        safe_divide(countif(l.lateness_key is not null), count(*)) as schedule_match_rate
    from {{ ref('stg_arrivals') }} as a
    left join {{ ref('int_stop_lateness') }} as l
        on l.service_date = a.service_date
        and l.trip_id = a.trip_id
        and l.stop_sequence = a.stop_sequence
    left join {{ ref('int_scheduled_timepoints') }} as s
        on s.service_date = a.service_date
        and s.trip_id = a.trip_id
        and s.stop_sequence = a.stop_sequence
    -- Only arrivals that could match: timepoints other than the origin.
    where s.trip_id is not null and not s.is_origin
    group by a.service_date
),

joined as (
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
        m.schedule_match_rate,
        coalesce(c.complete, false) as complete
    from lateness as l
    left join {{ ref('ghost_trips_daily') }} as g using (service_date)
    left join {{ ref('int_day_completeness') }} as c using (service_date)
    left join match_rate as m using (service_date)
)

select
    * except (ghost_pct, canceled_pct),
    complete and coalesce(schedule_match_rate, 0) >= 0.8 as trip_counts_reliable,
    if(complete and coalesce(schedule_match_rate, 0) >= 0.8, ghost_pct, null) as ghost_pct,
    if(complete and coalesce(schedule_match_rate, 0) >= 0.8, canceled_pct, null) as canceled_pct
from joined
