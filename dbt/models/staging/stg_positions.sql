select service_date, vehicle_id, trip_id, route_id, lat, lon, ts
from {{ source('raw', 'positions') }}
where vehicle_id is not null and vehicle_id != ''
