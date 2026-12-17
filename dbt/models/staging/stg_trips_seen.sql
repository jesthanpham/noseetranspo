select service_date, trip_id, route_id, pings, first_ping, last_ping
from {{ source('raw', 'trips_seen') }}
