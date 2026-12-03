-- Scheduled arrival time at every timepoint stop of every scheduled trip.
select
    st.service_date,
    st.trip_id,
    st.route_id,
    s.stop_id,
    s.stop_sequence,
    timestamp_add({{ service_day_origin('st.service_date') }}, interval s.arrival_s second) as scheduled_at
from {{ ref('int_scheduled_trips') }} as st
inner join {{ ref('stg_stop_times') }} as s
    on s.feed_version = st.feed_version
    and s.trip_id = st.trip_id
where s.is_timepoint
    and s.arrival_s is not null
