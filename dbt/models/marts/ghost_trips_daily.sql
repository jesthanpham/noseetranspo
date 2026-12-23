-- Ghost bus: a scheduled trip with no vehicle positions at all that day and no cancellation notice.
-- A trip we saw but could not time at every stop is not a ghost. A ghost can be a real no-show or a
-- tracking gap; the site says so.
--
-- Buses only. OC Transpo's vehicle feed carries no O-Train positions (rail is route_type 0), so a
-- train trip never has a ping and every one of them would count as a ghost: 629 of the 680 ghosts
-- on 2026-12-19 were trains. A route missing from routes.txt has no type and is kept as a bus.
--
-- Unknown trip: also has no positions and no cancellation, but we were watching for less than 20
-- minutes of its scheduled time because of collector gaps, so it could have run without us seeing it.
-- Trips that no gap touches are always judged, however short. 20 minutes comes from cutting 50-minute
-- holes into three days of real data (docs/feed-findings.md).
with scheduled as (
    select distinct service_date, trip_id
    from {{ ref('int_scheduled_trips') }}
    where coalesce(route_type, 3) != 0
),

seen as (
    select distinct service_date, trip_id from {{ ref('stg_trips_seen') }}
),

canceled as (
    select distinct service_date, trip_id from {{ ref('stg_trip_statuses') }} where ever_canceled
),

spans as (
    select service_date, trip_id, min(scheduled_at) as starts_at, max(scheduled_at) as ends_at
    from {{ ref('int_scheduled_timepoints') }}
    group by service_date, trip_id
),

-- Matched on time, not on service day: a trip can run past midnight into the next day's gaps.
hidden as (
    select s.service_date, s.trip_id
    from spans as s
    inner join {{ ref('int_collector_gaps') }} as g
        on g.gap_start < s.ends_at
        and g.gap_end > s.starts_at
    group by s.service_date, s.trip_id, s.starts_at, s.ends_at
    having timestamp_diff(s.ends_at, s.starts_at, second)
        - sum(timestamp_diff(least(s.ends_at, g.gap_end), greatest(s.starts_at, g.gap_start), second))
        < 20 * 60
),

trips as (
    select
        s.service_date,
        c.trip_id is not null as is_canceled,
        c.trip_id is null and v.trip_id is null and h.trip_id is null as is_ghost,
        c.trip_id is null and v.trip_id is null and h.trip_id is not null as is_unknown
    from scheduled as s
    left join seen as v using (service_date, trip_id)
    left join canceled as c using (service_date, trip_id)
    left join hidden as h using (service_date, trip_id)
)

select
    service_date,
    count(*) as scheduled_trips,
    countif(is_canceled) as canceled_trips,
    countif(is_ghost) as ghost_trips,
    countif(is_unknown) as unknown_trips,
    safe_divide(countif(is_canceled), count(*)) as canceled_pct,
    safe_divide(countif(is_ghost), count(*)) as ghost_pct
from trips
group by service_date
