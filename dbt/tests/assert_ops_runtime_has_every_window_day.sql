{{ config(tags=['ops']) }}

-- Every day in the weekday window that has lateness rows for the /ops routes must be in the per-day runtime
-- model. That model only rebuilds the last lookback_days days, so if the ops build is broken for longer,
-- days go missing from the page without anything else noticing. The fix is a manual run of the Daily
-- pipeline workflow with the first missing date.
select
    w.service_date,
    count(*) as lateness_rows
from {{ ref('ops_weekday_window') }} as w
inner join {{ ref('int_stop_lateness') }} as l
    on l.service_date = w.service_date
    and {{ in_ops_range('l.service_date') }}
left join (
    select distinct service_date from {{ ref('ops_runtime_daily') }}
    where {{ in_ops_range('service_date') }}
) as r on r.service_date = w.service_date
where l.route_short_name in ({{ ops_route_list() }})
    and r.service_date is null
group by w.service_date
