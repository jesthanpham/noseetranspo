select
    feed_version,
    stop_id,
    safe_cast(stop_lat as float64) as lat,
    safe_cast(stop_lon as float64) as lon
from {{ source('raw', 'static_stops') }}
