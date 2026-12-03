-- Stretches of a day with no vehicle-position poll. Polls run every 60 s, so an interval over
-- 90 s means at least one poll was missed. Day edges count, so a dead collector shows up.
with polls as (
    select service_date, polled_at as t
    from {{ ref('stg_polls') }}
    where feed = 'vehicle_positions'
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
    extract(hour from datetime(gap_start, 'America/Toronto')) as start_hour
from intervals
where gap_end is not null
    and timestamp_diff(gap_end, gap_start, second) > 90
