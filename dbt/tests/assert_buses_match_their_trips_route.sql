-- Buses credited with a trip on another route than the one the feed says they are on. It means trip ids
-- are being read against the wrong schedule: OC Transpo reuses ids for other trips when it publishes a
-- new one. There were 41 on 2026-12-24, the day of a change, and 0 or 1 on the nine days around it.
{{ data_alert() }}
with days as (
    select distinct service_date, vehicle_id, trip_id, route_id
    from {{ ref('stg_positions') }}
    where service_date >= date_sub(current_date('America/Toronto'), interval {{ var('lookback_days') }} day)
)

select d.service_date, count(distinct concat(d.vehicle_id, '|', d.trip_id)) as wrong_route
from days as d
inner join {{ ref('int_scheduled_trips') }} as s
    on s.service_date = d.service_date
    and s.trip_id = d.trip_id
where d.route_id != '' and d.route_id != s.route_id and d.route_id != s.route_short_name
group by d.service_date
having count(distinct concat(d.vehicle_id, '|', d.trip_id)) >= 5
