-- Running time by segment and time band over the weekday window: one row per cell, a pair of neighbouring
-- timepoints in one band. Trips are pooled by the pair of stops, whatever their stopping pattern. All times
-- are unrounded seconds.
--
-- A segment that no trip is scheduled over in a band has no row there. One that is scheduled but was hardly
-- measured keeps its row, with its counts and meets_minimum false.
--
-- excess = observed minus scheduled, worked out per trip. The flags use it and never the difference between
-- two medians, because scheduled runtime often varies within a cell.
{%- set cell = 'route_short_name, direction_id, stop_id, to_stop_id, band' %}
with trips as (
    select
        d.*,
        d.observed_s - d.scheduled_s as excess_s
    from {{ ref('ops_runtime_daily') }} as d
    inner join {{ ref('ops_weekday_window') }} as w on w.service_date = d.service_date
    where {{ in_ops_range('d.service_date') }}
        and d.to_stop_id is not null
        and d.band is not null
        and d.direction_id is not null
),

-- percentile_cont only exists as a window function in BigQuery, hence the distinct.
percentiles as (
    select distinct
        {{ cell }},
        percentile_cont(scheduled_s, 0.5) over (partition by {{ cell }}) as scheduled_median_s,
        percentile_cont(observed_s, 0.5) over (partition by {{ cell }}) as observed_median_s,
        percentile_cont(observed_s, 0.85) over (partition by {{ cell }}) as observed_p85_s,
        percentile_cont(excess_s, 0.5) over (partition by {{ cell }}) as excess_median_s,
        percentile_cont(excess_s, 0.85) over (partition by {{ cell }}) as excess_p85_s,
        percentile_cont(lateness_s, 0.5) over (partition by {{ cell }}) as from_lateness_median_s
    from trips
    where observed_s is not null
),

counts as (
    select
        {{ cell }},
        count(*) as scheduled_trips,
        countif(observed_s is not null) as trips,
        count(distinct if(observed_s is not null, service_date, null)) as days,
        min(if(observed_s is not null, service_date, null)) as first_date,
        max(if(observed_s is not null, service_date, null)) as last_date
    from trips
    group by {{ cell }}
),

-- Patterns in rank order, each adding the segments not listed yet, in its own order.
segment_order as (
    select
        route_short_name,
        direction_id,
        stop_id,
        to_stop_id,
        min(pattern_rank * 1000 + position) as row_order,
        min(pattern_rank) = 1 as in_main_pattern
    from {{ ref('ops_patterns') }}
    where to_stop_id is not null
    group by route_short_name, direction_id, stop_id, to_stop_id
),

cells as (
    select
        c.*,
        o.row_order,
        o.in_main_pattern,
        p.scheduled_median_s,
        p.observed_median_s,
        p.observed_p85_s,
        p.excess_median_s,
        p.excess_p85_s,
        p.from_lateness_median_s,
        c.trips >= {{ var('ops_min_trips') }} and c.days >= {{ var('ops_min_days') }} as meets_minimum,
        -- The median bus gets to the start of the segment early and waits there, so a long runtime is
        -- holding and not lost time.
        coalesce(p.from_lateness_median_s < {{ var('ops_hold_s') }}, false) as is_held
    from counts as c
    inner join segment_order as o
        on o.route_short_name = c.route_short_name
        and o.direction_id = c.direction_id
        and o.stop_id = c.stop_id
        and o.to_stop_id = c.to_stop_id
    left join percentiles as p
        on p.route_short_name = c.route_short_name
        and p.direction_id = c.direction_id
        and p.stop_id = c.stop_id
        and p.to_stop_id = c.to_stop_id
        and p.band = c.band
),

judged as (
    select
        *,
        meets_minimum and excess_median_s >= {{ var('ops_floor_s') }} as runs_over,
        meets_minimum and not is_held and excess_median_s >= {{ var('ops_floor_s') }} as is_short
    from cells
)

select
    j.* except (is_short),
    -- At most three per direction and band.
    j.is_short and row_number() over (
        partition by j.route_short_name, j.direction_id, j.band, j.is_short
        order by j.excess_median_s desc, j.row_order
    ) <= 3 as too_little_time,
    j.meets_minimum and j.excess_p85_s <= -{{ var('ops_floor_s') }} as more_time_than_needed,
    coalesce(a.stop_name, concat('stop ', j.stop_id)) as from_stop_name,
    coalesce(b.stop_name, concat('stop ', j.to_stop_id)) as to_stop_name
from judged as j
left join {{ ref('ops_stop_names') }} as a on a.stop_id = j.stop_id
left join {{ ref('ops_stop_names') }} as b on b.stop_id = j.to_stop_id
