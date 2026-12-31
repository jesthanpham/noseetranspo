{{
    config(
        materialized='incremental',
        incremental_strategy='insert_overwrite',
        partition_by={'field': 'service_date', 'data_type': 'date'},
        full_refresh=false,
    )
}}

-- Bus trips that ran while the feed had the bus under another trip: still signed on to its previous
-- one, or under a made-up id that isn't in the schedule. Without this they look like no-shows
-- (docs/feed-findings.md, 2026-12-24).
--
-- A trip counts as run when one bus that worked the same block (the chain of trips one bus is planned
-- to do) that day passed within 350 m of at least 80% of its stops, in the right direction, around the
-- scheduled time. Only positions the bus's own label can't explain are used: a label that isn't in the
-- schedule, or one whose trip is over, meaning past its scheduled end and its last timed stop. So a bus
-- on its proper trip, even a very late one, never vouches for another.
--
-- Raw positions are deleted after 60 days, so this can't be rebuilt from scratch: each run replaces the
-- last `lookback_days` days (or from `rebuild_from`), and a full refresh leaves the table alone.
-- A day only gets replaced when the run finds at least one trip for it. If a rule change leaves a day
-- with none, delete that day's rows by hand.
with days as (
    select distinct service_date
    from {{ ref('stg_trips_seen') }}
    where {{ in_rebuild_window('service_date') }}
),

stop_times as (
    select *
    from {{ ref('stg_stop_times') }}
    where {{ schedule_in_use(ref('int_static_version'), ref('stg_static_versions')) }}
),

blocks as (
    select feed_version, trip_id, block_id
    from {{ ref('stg_trips') }}
    where {{ schedule_in_use(ref('int_static_version'), ref('stg_static_versions')) }}
),

trips as (
    select
        st.service_date,
        st.feed_version,
        st.trip_id,
        t.block_id,
        min(p.scheduled_at) as starts_at,
        max(p.scheduled_at) as ends_at
    from {{ ref('int_scheduled_trips') }} as st
    inner join days as d on d.service_date = st.service_date
    inner join blocks as t
        on t.feed_version = st.feed_version
        and t.trip_id = st.trip_id
    inner join {{ ref('int_scheduled_timepoints') }} as p
        on p.service_date = st.service_date
        and p.trip_id = st.trip_id
    where coalesce(st.route_type, 3) != 0
        and t.block_id is not null
        and {{ in_rebuild_window('p.service_date') }}
    group by st.service_date, st.feed_version, st.trip_id, t.block_id
),

-- Trips with no positions, or too few to have been driven (a bus that only signed on).
unseen as (
    select t.*
    from trips as t
    left join {{ ref('stg_trips_seen') }} as v
        on v.service_date = t.service_date
        and v.trip_id = t.trip_id
        and v.pings >= 5
    where v.trip_id is null
),

last_timed as (
    select a.service_date, a.trip_id, max(a.arrived_at) as arrived_at
    from {{ ref('stg_arrivals') }} as a
    inner join days as d on d.service_date = a.service_date
    group by a.service_date, a.trip_id
),

pings as (
    select
        p.*,
        t.block_id,
        greatest(t.ends_at, coalesce(a.arrived_at, t.ends_at)) as label_ends_at
    from {{ ref('stg_positions') }} as p
    inner join days as d on d.service_date = p.service_date
    left join trips as t
        on t.service_date = p.service_date
        and t.trip_id = p.trip_id
    left join last_timed as a
        on a.service_date = p.service_date
        and a.trip_id = p.trip_id
    where {{ in_rebuild_window('p.service_date') }}
),

block_buses as (
    select distinct service_date, block_id, vehicle_id from pings where block_id is not null
),

-- The bus's closest pass to each stop of the unseen trip. Degrees to metres at Ottawa's latitude.
passes as (
    select
        u.service_date,
        u.trip_id,
        u.starts_at,
        u.ends_at,
        p.vehicle_id,
        s.stop_sequence,
        p.ts,
        sqrt(pow((p.lat - g.lat) * 111200, 2) + pow((p.lon - g.lon) * 78100, 2)) as metres
    from unseen as u
    inner join block_buses as b
        on b.service_date = u.service_date
        and b.block_id = u.block_id
    inner join pings as p
        on p.service_date = b.service_date
        and p.vehicle_id = b.vehicle_id
        and p.ts between timestamp_sub(u.starts_at, interval 10 minute)
        and timestamp_add(u.ends_at, interval 40 minute)
        and (
            p.label_ends_at is null
            or p.trip_id = u.trip_id
            or p.ts > timestamp_sub(p.label_ends_at, interval 1 minute)
        )
    inner join stop_times as s
        on s.feed_version = u.feed_version
        and s.trip_id = u.trip_id
    inner join {{ ref('stg_stops') }} as g
        on g.feed_version = u.feed_version
        and g.stop_id = s.stop_id
),

closest as (
    select
        service_date,
        trip_id,
        vehicle_id,
        starts_at,
        ends_at,
        stop_sequence,
        min(metres) as metres,
        array_agg(ts order by metres limit 1)[offset(0)] as passed_at
    from passes
    group by service_date, trip_id, vehicle_id, starts_at, ends_at, stop_sequence
),

halves as (
    select
        *,
        ntile(2) over (partition by service_date, trip_id, vehicle_id order by stop_sequence) as half
    from closest
),

runs as (
    select
        service_date,
        trip_id,
        vehicle_id,
        safe_divide(countif(metres <= 350), count(*)) as stops_passed_pct,
        -- Average time at the second half of the stops minus the first half: about half the trip's
        -- length for a bus that drove it, near zero or negative for one parked or going the other way.
        avg(if(half = 2, timestamp_diff(passed_at, starts_at, second), null))
        - avg(if(half = 1, timestamp_diff(passed_at, starts_at, second), null)) as progress_s,
        any_value(timestamp_diff(ends_at, starts_at, second)) as scheduled_s,
        avg(unix_seconds(passed_at)) as ran_at,
        any_value(unix_seconds(starts_at) + unix_seconds(ends_at)) / 2 as due_at
    from halves
    group by service_date, trip_id, vehicle_id
),

matches as (
    select * from runs where stops_passed_pct >= 0.8 and progress_s >= 0.25 * scheduled_s
)

-- One drive can fit two unseen trips on the same road, a few minutes apart. It counts for the trip
-- whose time it was closest to. Two matches of a bus within 15 minutes of each other are one drive.
select m.service_date, m.trip_id, min(m.vehicle_id) as vehicle_id
from matches as m
left join matches as closer
    on closer.service_date = m.service_date
    and closer.vehicle_id = m.vehicle_id
    and closer.trip_id != m.trip_id
    and abs(closer.ran_at - m.ran_at) < 900
    and (
        abs(closer.ran_at - closer.due_at) < abs(m.ran_at - m.due_at)
        or (abs(closer.ran_at - closer.due_at) = abs(m.ran_at - m.due_at) and closer.trip_id < m.trip_id)
    )
where closer.trip_id is null
group by m.service_date, m.trip_id
