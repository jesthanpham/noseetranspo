-- Early, on time and late over the weekday window, with the same on-time rule as the home page (on_time in
-- int_stop_lateness). One row per time band (stop_id null) and one per timepoint in each band. Each trip's
-- first and last stop are left out. Under ops_min_trips arrivals there are no percentages.
with stops as (
    select d.*
    from {{ ref('ops_runtime_daily') }} as d
    inner join {{ ref('ops_weekday_window') }} as w on w.service_date = d.service_date
    where {{ in_ops_range('d.service_date') }}
        and d.band is not null
        and d.direction_id is not null
),

counts as (
    select
        route_short_name,
        direction_id,
        band,
        cast(null as string) as stop_id,
        countif(lateness_s is not null) as arrivals,
        countif(lateness_s < {{ var('on_time_early_s') }}) as early,
        countif(on_time) as on_time,
        countif(lateness_s > {{ var('on_time_late_s') }}) as late
    from stops
    group by route_short_name, direction_id, band
    union all
    select
        route_short_name,
        direction_id,
        band,
        stop_id,
        countif(lateness_s is not null),
        countif(lateness_s < {{ var('on_time_early_s') }}),
        countif(on_time),
        countif(lateness_s > {{ var('on_time_late_s') }})
    from stops
    group by route_short_name, direction_id, band, stop_id
),

stop_order as (
    select
        route_short_name,
        direction_id,
        stop_id,
        min(pattern_rank * 1000 + position) as row_order,
        min(pattern_rank) = 1 as in_main_pattern
    from {{ ref('ops_patterns') }}
    group by route_short_name, direction_id, stop_id
)

select
    c.route_short_name,
    c.direction_id,
    c.band,
    c.stop_id,
    if(c.stop_id is null, null, coalesce(n.stop_name, concat('stop ', c.stop_id))) as stop_name,
    o.row_order,
    o.in_main_pattern,
    c.arrivals,
    if(c.arrivals >= {{ var('ops_min_trips') }}, c.early / c.arrivals, null) as pct_early,
    if(c.arrivals >= {{ var('ops_min_trips') }}, c.on_time / c.arrivals, null) as pct_on_time,
    if(c.arrivals >= {{ var('ops_min_trips') }}, c.late / c.arrivals, null) as pct_late
from counts as c
left join stop_order as o
    on o.route_short_name = c.route_short_name
    and o.direction_id = c.direction_id
    and o.stop_id = c.stop_id
left join {{ ref('ops_stop_names') }} as n on n.stop_id = c.stop_id
