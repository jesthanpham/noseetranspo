-- Scheduled arrival time at every timepoint stop of every scheduled trip. The trip's first stop is
-- flagged: buses wait there before leaving, so an "arrival" at the origin isn't comparable.
with first_stops as (
    select feed_version, trip_id, min(stop_sequence) as first_sequence
    from {{ ref('stg_stop_times') }}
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
    s.stop_sequence = f.first_sequence as is_origin,
    timestamp_add({{ service_day_origin('st.service_date') }}, interval s.arrival_s second) as scheduled_at
from {{ ref('int_scheduled_trips') }} as st
inner join {{ ref('stg_stop_times') }} as s
    on s.feed_version = st.feed_version
    and s.trip_id = st.trip_id
inner join first_stops as f
    on f.feed_version = st.feed_version
    and f.trip_id = st.trip_id
where s.is_timepoint
    and s.arrival_s is not null
