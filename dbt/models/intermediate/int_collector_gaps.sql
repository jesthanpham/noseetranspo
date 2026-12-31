-- Stretches of a day with no good poll of a feed (int_polls). Polls run every 60 s, so an interval over
-- 90 s means at least one poll was missed. Day edges count, so a dead collector shows up.
--
-- Only the vehicle feed's gaps count towards uptime and completeness. Gaps in trip updates, where
-- cancellation notices come from, are only used by ghost_trips_daily.
with last_day as (
    select max(service_date) as service_date from {{ ref('int_service_dates') }}
),

-- The morning after the last day, up to 6 a.m., for that day's late-night trips. It isn't a service day
-- here yet, so it never counts as one. A day loaded before late polls were kept (no counts) says nothing
-- about its night, which must not read as an outage. A day with no good poll at all was an outage.
night as (
    select date_add(d.service_date, interval 1 day) as service_date
    from last_day as d
    left join {{ ref('stg_polls') }} as p
        on p.service_date = d.service_date
        and p.feed = 'vehicle_positions'
        and p.is_fresh
    group by d.service_date
    having count(p.polled_at) = 0 or count(p.records) > 0
),

windows as (
    select
        service_date,
        {{ local_midnight('service_date') }} as opens_at,
        {{ local_midnight('date_add(service_date, interval 1 day)') }} as closes_at
    from {{ ref('int_service_dates') }}
    union all
    select
        service_date,
        {{ local_midnight('service_date') }},
        timestamp(datetime(service_date, time(6, 0, 0)), 'America/Toronto')
    from night
),

points as (
    select p.feed, p.service_date, p.polled_at as t
    from {{ ref('int_polls') }} as p
    inner join windows as w on w.service_date = p.service_date and p.polled_at < w.closes_at
    where p.is_good
    union all
    select 'vehicle_positions', service_date, opens_at from windows
    union all
    select 'vehicle_positions', service_date, closes_at from windows
    union all
    select 'trip_updates', service_date, opens_at from windows
    union all
    select 'trip_updates', service_date, closes_at from windows
),

intervals as (
    select
        feed,
        service_date,
        t as gap_start,
        lead(t) over (partition by feed, service_date order by t) as gap_end
    from points
)

select
    feed,
    service_date,
    gap_start,
    gap_end,
    cast(round(timestamp_diff(gap_end, gap_start, second) / 60.0) as int64) - 1 as missed_minutes,
    extract(hour from datetime(gap_start, 'America/Toronto')) as start_hour,
    -- Does the gap overlap 07:00-09:00 or 15:00-18:00 Ottawa time on its service day?
    (
        gap_start < timestamp(datetime(service_date, time(9, 0, 0)), 'America/Toronto')
        and gap_end > timestamp(datetime(service_date, time(7, 0, 0)), 'America/Toronto')
    ) or (
        gap_start < timestamp(datetime(service_date, time(18, 0, 0)), 'America/Toronto')
        and gap_end > timestamp(datetime(service_date, time(15, 0, 0)), 'America/Toronto')
    ) as overlaps_rush_hour
from intervals
where gap_end is not null
    and timestamp_diff(gap_end, gap_start, second) > 90
