-- A day with complete collection and trips seen must have lateness rows. Without them it drops out of
-- network_daily, and an empty mart passes every other test. Days before the first poll are not in
-- int_day_completeness, and incomplete days or days with no buses at all are left alone.
-- This blocks the site until the day is fixed: rerun the daily workflow with that date, which reloads
-- it and rebuilds its lateness. If it still fails, the feed and the schedule disagree on trip ids.
select
    d.service_date,
    count(distinct v.trip_id) as trips_seen
from {{ ref('int_day_completeness') }} as d
inner join {{ ref('stg_trips_seen') }} as v on v.service_date = d.service_date
left join (select distinct service_date from {{ ref('int_stop_lateness') }}) as l
    on l.service_date = d.service_date
where d.complete
    and l.service_date is null
group by d.service_date
