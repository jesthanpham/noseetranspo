{% set rel = source('raw', 'static_stops') %}
select
    feed_version,
    stop_id,
    {{ optional_col(rel, 'stop_name') }} as stop_name,
    safe_cast(stop_lat as float64) as lat,
    safe_cast(stop_lon as float64) as lon
from {{ rel }}
