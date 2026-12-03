select service_date, trip_id, route_id, ever_canceled, last_relationship, last_seen
from {{ source('raw', 'trip_statuses') }}
