-- Stretches of a day with no fresh vehicle-position poll. Polls run every 60 s, so an interval over
-- 90 s means at least one poll was missed. Day edges count, so a dead collector shows up, and stale
-- polls (feed not updating) count as missed.
with polls as (
    select service_date, polled_at as t
    from {{ ref('stg_polls') }}
    where feed = 'vehicle_positions' and is_fresh
),

edges as (
    select service_date, {{ local_midnight('service_date') }} as t from {{ ref('int_service_dates') }}
    union all
    select service_date, {{ local_midnight('date_add(service_date, interval 1 day)') }} as t
    from {{ ref('int_service_dates') }}
),

points as (
    select * from polls
    union all
    select * from edges
),

intervals as (
    select
        service_date,
        t as gap_start,
        lead(t) over (partition by service_date order by t) as gap_end
    from points
)

select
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
