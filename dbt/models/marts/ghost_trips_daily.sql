-- Ghost bus: a scheduled trip with no vehicle positions at all that day and no cancellation notice.
-- A trip we saw but could not time at every stop is not a ghost. A ghost can be a real no-show or a
-- tracking gap; the site says so.
with scheduled as (
    select distinct service_date, trip_id from {{ ref('int_scheduled_trips') }}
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
