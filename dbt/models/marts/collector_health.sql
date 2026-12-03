select
    service_date,
    polls,
    expected_polls,
    safe_divide(polls, expected_polls) as uptime_pct,
    missed_minutes,
    rush_hour_gap,
    complete
from {{ ref('int_day_completeness') }}
