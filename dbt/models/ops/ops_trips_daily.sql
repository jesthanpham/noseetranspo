{{
    config(
        materialized='incremental',
        incremental_strategy='insert_overwrite',
        partition_by={'field': 'service_date', 'data_type': 'date'},
    )
}}

-- Every scheduled trip of the /ops routes with its direction and headsign. Trip ids are reused between
-- schedule versions, so the version is part of the join.
with trips as (
    select feed_version, trip_id, direction_id, trip_headsign
    from {{ ref('stg_trips') }}
    where {{ schedule_in_use(ref('int_static_version'), ref('stg_static_versions')) }}
)

select
    st.service_date,
    st.feed_version,
    st.trip_id,
    st.route_short_name,
    t.direction_id,
    t.trip_headsign
from {{ ref('int_scheduled_trips') }} as st
inner join trips as t
    on t.feed_version = st.feed_version
    and t.trip_id = st.trip_id
where st.route_short_name in ({{ ops_route_list() }})
    and {{ in_rebuild_window('st.service_date') }}
