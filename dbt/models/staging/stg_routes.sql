{% set rel = source('raw', 'static_routes') %}
select
    feed_version,
    route_id,
    {{ optional_col(rel, 'route_short_name') }} as route_short_name,
    {{ optional_col(rel, 'route_long_name') }} as route_long_name,
    {{ optional_col(rel, 'route_type', 'int64') }} as route_type
from {{ rel }}
