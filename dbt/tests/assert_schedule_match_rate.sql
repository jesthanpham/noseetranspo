-- At least 80% of recent arrivals at timepoints should match the schedule. A lower rate means the
-- realtime and static feeds disagree (wrong schedule version, changed stop sequences). Those days
-- don't publish ghost or cancellation shares; this warning says why.
{{ config(severity='warn') }}
select service_date, schedule_match_rate
from {{ ref('network_daily') }}
where service_date >= date_sub(current_date('America/Toronto'), interval 7 day)
    and schedule_match_rate < 0.8
