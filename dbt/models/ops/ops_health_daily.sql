{{
    config(
        materialized='incremental',
        incremental_strategy='insert_overwrite',
        partition_by={'field': 'service_date', 'data_type': 'date'},
    )
}}

-- What each day of the feed was missing, for the whole network. A count that couldn't be made is null,
-- which the page shows as "not counted". It is never 0.
with days as (
    select * from {{ ref('int_day_completeness') }}
    where {{ in_rebuild_window('service_date') }}
),

-- One row per vehicle poll, under the Ottawa date it was made on. The early polls are stored twice.
fetched as (
    select
        date(polled_at, 'America/Toronto') as service_date,
        polled_at,
        logical_or(is_fresh) as is_fresh,
        max(records) as records
    from {{ ref('stg_polls') }}
    where feed = 'vehicle_positions'
    group by polled_at
),

-- int_polls says whether a poll was any good, but not why. A low poll is a fresh one that was no good.
-- Days loaded before vehicles were counted can't have low polls told apart.
polls as (
    select
        f.service_date,
        countif(not f.is_fresh) as stale_polls,
        if(
            countif(f.is_fresh) = 0 or countif(f.is_fresh and f.records is null) > 0,
            null,
            countif(f.is_fresh and not p.is_good)
        ) as low_polls
    from fetched as f
    inner join {{ ref('int_polls') }} as p
        on p.feed = 'vehicle_positions'
        and p.polled_at = f.polled_at
    where {{ in_rebuild_window('f.service_date') }}
    group by f.service_date
),

seen as (
    select distinct service_date, trip_id
    from {{ ref('stg_trips_seen') }}
    where {{ in_rebuild_window('service_date') }}
),

scheduled as (
    select distinct service_date, trip_id
    from {{ ref('int_scheduled_trips') }}
    where {{ in_rebuild_window('service_date') }}
),

trip_ids as (
    select
        v.service_date,
        count(*) as live_trip_ids,
        countif(s.trip_id is null) as unmatched_trip_ids
    from seen as v
    left join scheduled as s
        on s.service_date = v.service_date
        and s.trip_id = v.trip_id
    group by v.service_date
),

relabelled as (
    select service_date, count(distinct trip_id) as trips
    from {{ ref('int_trips_mislabelled') }}
    where {{ in_rebuild_window('service_date') }}
    group by service_date
),

arrivals as (
    select distinct service_date, trip_id, stop_sequence
    from {{ ref('stg_arrivals') }}
    where {{ in_rebuild_window('service_date') }}
),

timepoints as (
    select
        t.service_date,
        count(*) as timepoints,
        countif(a.trip_id is null) as timepoints_without_arrival
    from {{ ref('int_scheduled_timepoints') }} as t
    inner join seen as v
        on v.service_date = t.service_date
        and v.trip_id = t.trip_id
    left join arrivals as a
        on a.service_date = t.service_date
        and a.trip_id = t.trip_id
        and a.stop_sequence = t.stop_sequence
    where coalesce(t.route_type, 3) != 0
        and not t.is_origin
        and not t.is_terminus
        and {{ in_rebuild_window('t.service_date') }}
    group by t.service_date
)

select
    d.service_date,
    d.complete,
    d.polls as good_polls,
    d.expected_polls,
    d.missed_minutes as gap_minutes,
    p.stale_polls,
    p.low_polls,
    i.live_trip_ids,
    i.unmatched_trip_ids,
    -- int_trips_mislabelled has no row for a day with none, so 0 is only right if trips were seen at all.
    if(i.service_date is null, null, coalesce(r.trips, 0)) as relabelled_trips,
    t.timepoints,
    t.timepoints_without_arrival
from days as d
left join polls as p on p.service_date = d.service_date
left join trip_ids as i on i.service_date = d.service_date
left join relabelled as r on r.service_date = d.service_date
left join timepoints as t on t.service_date = d.service_date
