{{
    config(
        materialized='incremental',
        incremental_strategy='insert_overwrite',
        partition_by={'field': 'service_date', 'data_type': 'date'},
        post_hook='{{ drop_days_without_trips() }}',
    )
}}

-- Scheduled arrival time at every timepoint stop of every scheduled trip. The trip's first and last
-- stops are flagged, because arrivals there can't be scored fairly. Buses wait at the first one before
-- leaving. The feed often drops a bus just before the last one, more often when it is running late, so
-- the last-stop arrivals we do have lean early.
-- Incremental, because the stop times of every schedule version are far more than the recent days need.
with stop_times as (
    select *
    from {{ ref('stg_stop_times') }}
    where {{ schedule_in_use(ref('int_static_version'), ref('stg_static_versions')) }}
),

trip_ends as (
    select feed_version, trip_id, min(stop_sequence) as first_sequence, max(stop_sequence) as last_sequence
    from stop_times
    group by feed_version, trip_id
)

select
    st.service_date,
    st.trip_id,
    st.route_id,
    st.route_short_name,
    st.route_type,
    s.stop_id,
    s.stop_sequence,
    s.stop_sequence = e.first_sequence as is_origin,
    s.stop_sequence = e.last_sequence as is_terminus,
    timestamp_add({{ service_day_origin('st.service_date') }}, interval s.arrival_s second) as scheduled_at
from {{ ref('int_scheduled_trips') }} as st
inner join stop_times as s
    on s.feed_version = st.feed_version
    and s.trip_id = st.trip_id
inner join trip_ends as e
    on e.feed_version = st.feed_version
    and e.trip_id = st.trip_id
where s.is_timepoint
    and s.arrival_s is not null
    and {{ in_rebuild_window('st.service_date') }}
