select
    service_date,
    trip_id,
    route_id,
    stop_id,
    stop_sequence,
    arrived_at,
    method,
    concat(cast(service_date as string), '|', trip_id, '|', cast(stop_sequence as string)) as arrival_key
from {{ source('raw', 'arrivals') }}
