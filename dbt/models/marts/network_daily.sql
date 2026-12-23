-- Whole-network numbers per service day. Ghost and cancellation numbers are published only for days
-- whose arrivals and trips mostly matched the schedule and where collector gaps hid at most 10% of
-- trips. A smaller gap is fine: the trips it hid are counted as unknown, not as ghosts.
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
    -- Only arrivals that could match: timepoints other than the first and last stop.
    where s.trip_id is not null and not s.is_origin and not s.is_terminus
    group by a.service_date
),

-- The arrival match rate can't see a trip whose id isn't in the schedule at all: it only counts
-- arrivals at scheduled timepoints. Those trips are counted here.
trip_match as (
    select
        v.service_date,
        safe_divide(countif(s.trip_id is not null), count(*)) as trip_match_rate
    from (select distinct service_date, trip_id from {{ ref('stg_trips_seen') }}) as v
    left join (select distinct service_date, trip_id from {{ ref('int_scheduled_trips') }}) as s
        on s.service_date = v.service_date
        and s.trip_id = v.trip_id
    group by v.service_date
),

joined as (
    select
        l.service_date,
        l.arrivals,
        l.avg_min_late,
        l.pct_on_time,
        g.scheduled_trips,
        g.ghost_trips,
        g.unknown_trips,
        g.ghost_pct,
        g.canceled_trips,
        g.canceled_pct,
        m.schedule_match_rate,
        t.trip_match_rate,
        coalesce(c.complete, false) as complete,
        -- A missing rate (nothing to match, for example no trips seen) counts as 0: not reliable.
        coalesce(safe_divide(g.unknown_trips, g.scheduled_trips), 1) <= 0.1
            and coalesce(m.schedule_match_rate, 0) >= 0.8
            and coalesce(t.trip_match_rate, 0) >= 0.8 as trip_counts_reliable
    from lateness as l
    left join {{ ref('ghost_trips_daily') }} as g using (service_date)
    left join {{ ref('int_day_completeness') }} as c using (service_date)
    left join match_rate as m using (service_date)
    left join trip_match as t using (service_date)
)

-- The counts are withheld with the shares: anything holding a count can work out the share itself.
-- The raw counts for every day stay in ghost_trips_daily.
select
    * except (ghost_trips, unknown_trips, ghost_pct, canceled_trips, canceled_pct),
    if(trip_counts_reliable, ghost_trips, null) as ghost_trips,
    if(trip_counts_reliable, unknown_trips, null) as unknown_trips,
    if(trip_counts_reliable, canceled_trips, null) as canceled_trips,
    if(trip_counts_reliable, ghost_pct, null) as ghost_pct,
    if(trip_counts_reliable, canceled_pct, null) as canceled_pct
from joined
