-- Ghost bus: a scheduled trip with no vehicle positions at all that day and no cancellation notice.
-- A trip we saw but could not time at every stop is not a ghost. A ghost can be a real no-show or a
-- tracking gap; the site says so.
--
-- Buses only. OC Transpo's vehicle feed carries no O-Train positions (rail is route_type 0), so a
-- train trip never has a ping and every one of them would count as a ghost: 629 of the 680 ghosts
-- on 2026-12-19 were trains. A route missing from routes.txt has no type and is kept as a bus.
with scheduled as (
    select distinct service_date, trip_id
    from {{ ref('int_scheduled_trips') }}
    where coalesce(route_type, 3) != 0
),

seen as (
    select distinct service_date, trip_id from {{ ref('stg_trips_seen') }}
),

canceled as (
    select distinct service_date, trip_id from {{ ref('stg_trip_statuses') }} where ever_canceled
)

select
    s.service_date,
    count(*) as scheduled_trips,
    countif(c.trip_id is not null) as canceled_trips,
    countif(c.trip_id is null and v.trip_id is null) as ghost_trips,
    safe_divide(countif(c.trip_id is not null), count(*)) as canceled_pct,
    safe_divide(countif(c.trip_id is null and v.trip_id is null), count(*)) as ghost_pct
from scheduled as s
left join seen as v using (service_date, trip_id)
left join canceled as c using (service_date, trip_id)
group by s.service_date
