-- One row: how far the data goes, and the constants the page prints, so that they have one source.
with loaded as (
    select max(service_date) as newest_loaded_day from {{ ref('stg_polls') }}
),

complete_days as (
    select max(service_date) as latest_complete_day
    from {{ ref('int_day_completeness') }}
    where complete
)

select
    l.newest_loaded_day,
    coalesce(d.complete, false) as newest_loaded_day_complete,
    c.latest_complete_day,
    '{{ var("ops_routes") | join(",") }}' as routes,
    {{ var('ops_window_days') }} as window_days,
    {{ var('ops_lookback_days') }} as lookback_days,
    {{ var('ops_min_trips') }} as min_trips,
    {{ var('ops_min_days') }} as min_days,
    {{ var('ops_floor_s') }} as floor_s,
    {{ var('ops_hold_s') }} as hold_s,
    {{ var('on_time_early_s') }} as on_time_early_s,
    {{ var('on_time_late_s') }} as on_time_late_s
from loaded as l
cross join complete_days as c
left join {{ ref('int_day_completeness') }} as d on d.service_date = l.newest_loaded_day
