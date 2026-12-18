-- A day with complete collection and trips seen must have lateness rows. Without them it drops out of
-- network_daily, and an empty mart passes every other test. Days before the first poll are not in
-- int_day_completeness, and incomplete days or days with no buses at all are left alone.
-- This blocks the site until the day is fixed: rerun the daily workflow with that date, which reloads
-- it and rebuilds its lateness. If it still fails, the feed and the schedule disagree on trip ids.
-- Only the last 7 days count, so a day that can't be repaired doesn't block the site for good.
select
    d.service_date,
    count(distinct v.trip_id) as trips_seen
from {{ ref('int_day_completeness') }} as d
inner join {{ ref('stg_trips_seen') }} as v on v.service_date = d.service_date
left join (select distinct service_date from {{ ref('int_stop_lateness') }}) as l
    on l.service_date = d.service_date
where d.complete
    and l.service_date is null
    and d.service_date >= date_sub(current_date('America/Toronto'), interval 7 day)
group by d.service_date
