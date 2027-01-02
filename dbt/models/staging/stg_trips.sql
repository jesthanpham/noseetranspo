{% set rel = source('raw', 'static_trips') %}
select
    feed_version,
    -- Filter on this to read only some versions (schedule_in_use). Null until the table is partitioned.
    {{ optional_col(rel, 'fetched_date', 'date', text=false) }} as fetched_date,
    trip_id,
    route_id,
    service_id,
    {{ optional_col(rel, 'trip_headsign') }} as trip_headsign,
    {{ optional_col(rel, 'direction_id', 'int64') }} as direction_id,
    {{ optional_col(rel, 'block_id') }} as block_id
from {{ rel }}
