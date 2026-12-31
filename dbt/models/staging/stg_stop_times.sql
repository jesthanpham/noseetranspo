{% set rel = source('raw', 'static_stop_times') %}
select
    feed_version,
    -- Filter on this to read only some versions (schedule_in_use). Null until the table is partitioned.
    {{ optional_col(rel, 'fetched_date', 'date', text=false) }} as fetched_date,
    trip_id,
    stop_id,
    safe_cast(stop_sequence as int64) as stop_sequence,
    nullif(trim(arrival_time), '') as arrival_time,
    {{ gtfs_seconds("nullif(trim(arrival_time), '')") }} as arrival_s,
    -- GTFS: timepoint 0 = approximate time, 1 or empty = exact time.
    coalesce({{ optional_col(rel, 'timepoint', 'int64') }}, 1) = 1 as is_timepoint
from {{ rel }}
