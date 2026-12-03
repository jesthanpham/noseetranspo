{% set rel = source('raw', 'static_stop_times') %}
select
    feed_version,
    trip_id,
    stop_id,
    safe_cast(stop_sequence as int64) as stop_sequence,
    nullif(trim(arrival_time), '') as arrival_time,
    {{ gtfs_seconds("nullif(trim(arrival_time), '')") }} as arrival_s,
    -- GTFS: timepoint 0 = approximate time, 1 or empty = exact time.
    coalesce({{ optional_col(rel, 'timepoint', 'int64') }}, 1) = 1 as is_timepoint
from {{ rel }}
