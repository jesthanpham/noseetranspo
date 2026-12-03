{{
    config(
        materialized='incremental',
        incremental_strategy='insert_overwrite',
        partition_by={'field': 'service_date', 'data_type': 'date'},
        cluster_by=['route_id'],
    )
}}

-- One row per observed arrival at a timepoint stop, compared with the schedule.
-- Incremental: each run rebuilds only the last `lookback_days` service days.
with arrivals as (
    select * from {{ ref('stg_arrivals') }}
    {% if is_incremental() %}
    where service_date >= date_sub(current_date('America/Toronto'), interval {{ var('lookback_days') }} day)
    {% endif %}
),

joined as (
    select
        a.service_date,
        a.trip_id,
        s.route_id,
        a.stop_id,
        a.stop_sequence,
        a.method,
        a.arrived_at,
        s.scheduled_at,
        timestamp_diff(a.arrived_at, s.scheduled_at, second) as lateness_s
    from arrivals as a
    inner join {{ ref('int_scheduled_timepoints') }} as s
        on s.service_date = a.service_date
        and s.trip_id = a.trip_id
        and s.stop_sequence = a.stop_sequence
        and s.stop_id = a.stop_id
)

select
    *,
    -- Early arrivals count as 0 minutes late, so early buses can't cancel out late ones.
    greatest(lateness_s, 0) / 60.0 as late_min,
    lateness_s between {{ var('on_time_early_s') }} and {{ var('on_time_late_s') }} as on_time,
    extract(hour from datetime(scheduled_at, 'America/Toronto')) as scheduled_hour
from joined
