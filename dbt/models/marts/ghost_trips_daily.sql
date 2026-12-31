{{
    config(
        materialized='incremental',
        incremental_strategy='insert_overwrite',
        partition_by={'field': 'service_date', 'data_type': 'date'},
        post_hook='{{ drop_days_without_trips(buses_only=true) }}',
    )
}}

-- Ghost bus: a scheduled trip with no bus on it at all that day and no cancellation notice.
-- A trip we saw but could not time at every stop is not a ghost, and neither is one a bus drove while
-- labelled as another trip (int_trips_mislabelled). A ghost can be a real no-show or a
-- tracking gap; the site says so.
--
-- Cancelled trip: had a cancellation notice and no bus ran it. OC Transpo often cancels a trip and then
-- finds a bus for it. A bus ran a cancelled trip if it was timed at half of the trip's stops or more:
-- fewer is usually a bus that signed on and never left, or turned back early. A bus that drove it while
-- labelled as another trip (int_trips_mislabelled) ran it too. If a collector gap hid part of the trip,
-- the half is of the part we watched: 60% watched means it needs 30% of the stops.
--
-- Buses only. OC Transpo's vehicle feed carries no O-Train positions (rail is route_type 0), so a
-- train trip never has a ping and every one of them would count as a ghost: 629 of the 680 ghosts
-- on 2026-12-19 were trains. A route missing from routes.txt has no type and is kept as a bus.
--
-- Unknown trip: would count as a ghost or as cancelled, but we were watching for less than 20 minutes
-- of its scheduled time because of collector gaps, so it could have run without us seeing it. A notice
-- doesn't settle it: most cancelled trips run after all (493 of 613 on Dec 17 to 22, 2026).
--
-- A trip with no bus and no notice is unknown too if an outage of the trip updates feed could have hidden
-- its notice: we were watching that feed for less than 30 minutes, from 30 minutes before the trip to 13
-- after it. Notices usually stay up until about 13 minutes after the trip should have ended. In a
-- test on 98 real notices, a 48-minute outage hid the whole notice for 22% of the trips it left under 30
-- minutes, and 5% of the others it touched (docs/feed-findings.md). A trip with a bus or a notice is never
-- affected.
--
-- Blind spot: a bus that signs on to a trip and never leaves is "seen", so that trip isn't a ghost.
-- Trips that no gap touches are always judged, however short. 20 minutes comes from cutting 50-minute
-- holes into three days of real data (docs/feed-findings.md).
--
-- Incremental like the models it reads. After a rule change, rebuild it with a full refresh.
with scheduled as (
    select distinct service_date, trip_id
    from {{ ref('int_scheduled_trips') }}
    where coalesce(route_type, 3) != 0 and {{ in_rebuild_window('service_date') }}
),

mislabelled as (
    select service_date, trip_id
    from {{ ref('int_trips_mislabelled') }}
    where {{ in_rebuild_window('service_date') }}
),

seen as (
    select service_date, trip_id
    from {{ ref('stg_trips_seen') }}
    where {{ in_rebuild_window('service_date') }}
    union distinct
    select service_date, trip_id from mislabelled
),

canceled as (
    select distinct service_date, trip_id
    from {{ ref('stg_trip_statuses') }}
    where ever_canceled and {{ in_rebuild_window('service_date') }}
),

spans as (
    select service_date, trip_id, min(scheduled_at) as starts_at, max(scheduled_at) as ends_at
    from {{ ref('int_scheduled_timepoints') }}
    where {{ in_rebuild_window('service_date') }}
    group by service_date, trip_id
),

-- Trips a collector gap touched, and how much of their scheduled time we were watching.
-- Matched on time, not on service day: a trip can run past midnight, and the next day's early gaps are
-- there from the first morning.
gapped as (
    select
        s.service_date,
        s.trip_id,
        timestamp_diff(s.ends_at, s.starts_at, second) as scheduled_s,
        timestamp_diff(s.ends_at, s.starts_at, second)
        - sum(timestamp_diff(least(s.ends_at, g.gap_end), greatest(s.starts_at, g.gap_start), second)) as watched_s
    from spans as s
    inner join {{ ref('int_collector_gaps') }} as g
        on g.feed = 'vehicle_positions'
        and g.gap_start < s.ends_at
        and g.gap_end > s.starts_at
    group by s.service_date, s.trip_id, s.starts_at, s.ends_at
),

hidden as (
    select service_date, trip_id from gapped where watched_s < 20 * 60
),

-- When each trip's cancellation notice would have been up, and the trips whose notice a trip updates
-- outage could have hidden.
notice_spans as (
    select
        service_date,
        trip_id,
        timestamp_sub(starts_at, interval 30 minute) as starts_at,
        timestamp_add(ends_at, interval 13 minute) as ends_at
    from spans
),

notice_hidden as (
    select s.service_date, s.trip_id
    from notice_spans as s
    inner join {{ ref('int_collector_gaps') }} as g
        on g.feed = 'trip_updates'
        and g.gap_start < s.ends_at
        and g.gap_end > s.starts_at
    group by s.service_date, s.trip_id, s.starts_at, s.ends_at
    having timestamp_diff(s.ends_at, s.starts_at, second)
        - sum(timestamp_diff(least(s.ends_at, g.gap_end), greatest(s.starts_at, g.gap_start), second)) < 30 * 60
),

stops as (
    select feed_version, trip_id, stop_sequence
    from {{ ref('stg_stop_times') }}
    where {{ schedule_in_use(ref('int_static_version'), ref('stg_static_versions')) }}
),

arrivals as (
    select service_date, trip_id, stop_sequence
    from {{ ref('stg_arrivals') }}
    where {{ in_rebuild_window('service_date') }}
),

ran as (
    select st.service_date, st.trip_id
    from {{ ref('int_scheduled_trips') }} as st
    inner join stops as s
        on s.feed_version = st.feed_version
        and s.trip_id = st.trip_id
    left join arrivals as a
        on a.service_date = st.service_date
        and a.trip_id = st.trip_id
        and a.stop_sequence = s.stop_sequence
    left join gapped as g
        on g.service_date = st.service_date
        and g.trip_id = st.trip_id
    where {{ in_rebuild_window('st.service_date') }}
    group by st.service_date, st.trip_id, g.watched_s, g.scheduled_s
    having count(distinct a.stop_sequence) > 0
        and count(distinct a.stop_sequence)
        >= 0.5 * coalesce(safe_divide(g.watched_s, g.scheduled_s), 1) * count(distinct s.stop_sequence)
    union distinct
    select service_date, trip_id from mislabelled
),

trips as (
    select
        s.service_date,
        c.trip_id is not null and r.trip_id is null and h.trip_id is null as is_canceled,
        c.trip_id is null and v.trip_id is null and h.trip_id is null and n.trip_id is null as is_ghost,
        (c.trip_id is null and v.trip_id is null and (h.trip_id is not null or n.trip_id is not null))
        or (c.trip_id is not null and r.trip_id is null and h.trip_id is not null) as is_unknown
    from scheduled as s
    left join seen as v using (service_date, trip_id)
    left join ran as r using (service_date, trip_id)
    left join canceled as c using (service_date, trip_id)
    left join hidden as h using (service_date, trip_id)
    left join notice_hidden as n using (service_date, trip_id)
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
