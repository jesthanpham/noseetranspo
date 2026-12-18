-- At least 80% of recent arrivals at timepoints, and of recent trips seen, should match the schedule.
-- A lower rate means the realtime and static feeds disagree (wrong schedule version, changed trip ids
-- or stop sequences). Those days don't publish ghost or cancellation shares; this warning says why.
{{ config(severity='warn') }}
select service_date, schedule_match_rate, trip_match_rate
from {{ ref('network_daily') }}
where service_date >= date_sub(current_date('America/Toronto'), interval 7 day)
    and (coalesce(schedule_match_rate, 0) < 0.8 or coalesce(trip_match_rate, 0) < 0.8)
