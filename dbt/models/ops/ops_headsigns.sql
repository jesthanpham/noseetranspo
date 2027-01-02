-- What each direction is called: every headsign on at least 10% of its scheduled trips, over the weekday
-- window, or on the latest complete day while the window is too short.
with days as (
    select service_date from {{ ref('ops_weekday_window') }}
    where (select count(*) from {{ ref('ops_weekday_window') }}) >= {{ var('ops_min_days') }}
    union distinct
    select max(service_date) from {{ ref('int_day_completeness') }}
    where complete
        and (select count(*) from {{ ref('ops_weekday_window') }}) < {{ var('ops_min_days') }}
),

counts as (
    select t.route_short_name, t.direction_id, t.trip_headsign, count(*) as trips
    from {{ ref('ops_trips_daily') }} as t
    inner join days as d on d.service_date = t.service_date
    where t.service_date >= date_sub({{ ops_today() }}, interval {{ var('ops_lookback_days') }} day)
        and t.direction_id is not null
    group by t.route_short_name, t.direction_id, t.trip_headsign
),

shares as (
    select
        *,
        trips / sum(trips) over (partition by route_short_name, direction_id) as share
    from counts
)

select
    route_short_name,
    direction_id,
    trip_headsign,
    trips,
    share,
    row_number() over (
        partition by route_short_name, direction_id order by trips desc, trip_headsign
    ) as headsign_rank
from shares
where share >= 0.1
    and trip_headsign is not null
