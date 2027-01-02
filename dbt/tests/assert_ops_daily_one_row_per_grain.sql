{{ config(tags=['ops']) }}

-- The per-day models behind /ops have one row per trip, and one per timepoint of a trip. A duplicate would
-- count a trip twice in every runtime and adherence figure it is part of.
select 'ops_trips_daily' as model, service_date, trip_id, cast(null as int64) as stop_sequence, count(*) as n
from {{ ref('ops_trips_daily') }}
where {{ in_ops_range('service_date') }}
group by service_date, trip_id
having count(*) > 1

union all

select 'ops_runtime_daily', service_date, trip_id, stop_sequence, count(*)
from {{ ref('ops_runtime_daily') }}
where {{ in_ops_range('service_date') }}
group by service_date, trip_id, stop_sequence
having count(*) > 1
