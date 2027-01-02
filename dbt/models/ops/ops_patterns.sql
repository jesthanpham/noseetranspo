-- The stopping patterns of each route and direction over the weekday window, one row per stop. A pattern is
-- a trip's ordered list of timepoints without its first and last stop. Rank 1 has the most scheduled trips.
-- Ties go to the lower first stop id, then to the whole list, so the order never changes between runs.
with stops as (
    select
        d.service_date,
        d.trip_id,
        d.route_short_name,
        d.direction_id,
        d.stop_id,
        d.to_stop_id,
        d.stop_sequence,
        row_number() over (partition by d.service_date, d.trip_id order by d.stop_sequence) as position
    from {{ ref('ops_runtime_daily') }} as d
    inner join {{ ref('ops_weekday_window') }} as w on w.service_date = d.service_date
    where {{ in_ops_range('d.service_date') }}
        and d.direction_id is not null
),

trips as (
    select
        service_date,
        trip_id,
        route_short_name,
        direction_id,
        string_agg(stop_id, '>' order by stop_sequence) as pattern,
        max(if(position = 1, stop_id, null)) as first_stop_id
    from stops
    group by service_date, trip_id, route_short_name, direction_id
),

ranked as (
    select
        route_short_name,
        direction_id,
        pattern,
        count(*) as trips,
        row_number() over (
            partition by route_short_name, direction_id
            order by count(*) desc, min(first_stop_id), pattern
        ) as pattern_rank
    from trips
    group by route_short_name, direction_id, pattern
)

select distinct
    r.route_short_name,
    r.direction_id,
    r.pattern_rank,
    r.trips as pattern_trips,
    s.position,
    s.stop_id,
    s.to_stop_id
from ranked as r
inner join trips as t
    on t.route_short_name = r.route_short_name
    and t.direction_id = r.direction_id
    and t.pattern = r.pattern
inner join stops as s
    on s.service_date = t.service_date
    and s.trip_id = t.trip_id
