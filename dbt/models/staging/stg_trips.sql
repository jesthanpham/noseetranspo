{% set rel = source('raw', 'static_trips') %}
select
    feed_version,
    trip_id,
    route_id,
    service_id,
    {{ optional_col(rel, 'trip_headsign') }} as trip_headsign,
    {{ optional_col(rel, 'block_id') }} as block_id
from {{ rel }}
