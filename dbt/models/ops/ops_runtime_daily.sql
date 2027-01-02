{{
    config(
        materialized='incremental',
        incremental_strategy='insert_overwrite',
        partition_by={'field': 'service_date', 'data_type': 'date'},
    )
}}

-- One row per scheduled timepoint of each trip on the /ops routes, without the trip's first and last stop.
-- Each row is also the start of a segment, which runs to the trip's next timepoint (to_stop_id, null on the
-- last row). The lateness columns are null where the bus got no arrival, and observed_s is null unless both
-- ends got one, so a missing arrival is never bridged. It is also null when it comes out as zero or less: two
-- buses can report one trip, and then the next stop can have an earlier arrival than this one.
--
-- Everything on the page about runtimes and adherence comes from here, so the two can't disagree.
with timepoints as (
    select
        s.service_date,
        s.trip_id,
        s.route_short_name,
        s.stop_id,
        s.stop_sequence,
        s.scheduled_at,
        l.arrived_at,
        l.lateness_s,
        l.on_time
    from {{ ref('int_scheduled_timepoints') }} as s
    left join {{ ref('int_stop_lateness') }} as l
        on l.service_date = s.service_date
        and l.trip_id = s.trip_id
        and l.stop_sequence = s.stop_sequence
        and {{ in_rebuild_window('l.service_date') }}
        and l.route_short_name in ({{ ops_route_list() }})
    where s.route_short_name in ({{ ops_route_list() }})
        and not s.is_origin
        and not s.is_terminus
        and {{ in_rebuild_window('s.service_date') }}
),

segments as (
    select
        *,
        lead(stop_id) over (partition by service_date, trip_id order by stop_sequence) as to_stop_id,
        lead(scheduled_at) over (partition by service_date, trip_id order by stop_sequence) as to_scheduled_at,
        lead(arrived_at) over (partition by service_date, trip_id order by stop_sequence) as to_arrived_at
    from timepoints
)

select
    s.service_date,
    s.trip_id,
    s.route_short_name,
    t.direction_id,
    s.stop_id,
    s.stop_sequence,
    -- By the scheduled time at this stop. A trip past midnight is outside the bands, whatever the hour.
    case
        when date(s.scheduled_at, 'America/Toronto') != s.service_date then null
        when extract(hour from datetime(s.scheduled_at, 'America/Toronto')) between 6 and 8 then 'am'
        when extract(hour from datetime(s.scheduled_at, 'America/Toronto')) between 9 and 14 then 'mid'
        when extract(hour from datetime(s.scheduled_at, 'America/Toronto')) between 15 and 17 then 'pm'
        when extract(hour from datetime(s.scheduled_at, 'America/Toronto')) between 18 and 23 then 'eve'
    end as band,
    s.lateness_s,
    s.on_time,
    s.to_stop_id,
    timestamp_diff(s.to_scheduled_at, s.scheduled_at, second) as scheduled_s,
    if(
        timestamp_diff(s.to_arrived_at, s.arrived_at, second) > 0,
        timestamp_diff(s.to_arrived_at, s.arrived_at, second),
        null
    ) as observed_s
from segments as s
inner join {{ ref('ops_trips_daily') }} as t
    on t.service_date = s.service_date
    and t.trip_id = s.trip_id
    and {{ in_rebuild_window('t.service_date') }}
