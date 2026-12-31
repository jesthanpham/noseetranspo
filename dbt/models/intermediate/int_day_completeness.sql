-- A day is incomplete if collector gaps add up to more than 30 minutes, or any single gap over
-- 10 minutes overlaps rush hour (07:00-09:00 or 15:00-18:00 Ottawa time). Only good polls
-- of the vehicle feed count (int_polls).
with gaps as (
    select
        service_date,
        sum(missed_minutes) as missed_minutes,
        logical_or(missed_minutes > 10 and overlaps_rush_hour) as rush_hour_gap
    from {{ ref('int_collector_gaps') }}
    where feed = 'vehicle_positions'
    group by service_date
),

polls as (
    select service_date, count(*) as polls
    from {{ ref('int_polls') }}
    where feed = 'vehicle_positions' and is_good
    group by service_date
)

select
    d.service_date,
    coalesce(p.polls, 0) as polls,
    timestamp_diff(
        {{ local_midnight('date_add(d.service_date, interval 1 day)') }},
        {{ local_midnight('d.service_date') }},
        minute
    ) as expected_polls,
    coalesce(g.missed_minutes, 0) as missed_minutes,
    coalesce(g.rush_hour_gap, false) as rush_hour_gap,
    coalesce(g.missed_minutes, 0) <= 30 and not coalesce(g.rush_hour_gap, false) as complete
from {{ ref('int_service_dates') }} as d
left join polls as p using (service_date)
left join gaps as g using (service_date)
