-- Trips the schedule says should run on each service day (calendar plus calendar_dates exceptions).
with sv as (
    select * from {{ ref('int_static_version') }}
),

regular as (
    select sv.service_date, sv.feed_version, c.service_id
    from sv
    inner join {{ ref('stg_calendar') }} as c
        on c.feed_version = sv.feed_version
        and sv.service_date between c.start_date and c.end_date
    where case extract(dayofweek from sv.service_date)
        when 1 then c.sunday
        when 2 then c.monday
        when 3 then c.tuesday
        when 4 then c.wednesday
        when 5 then c.thursday
        when 6 then c.friday
        when 7 then c.saturday
    end
),

exceptions as (
    select sv.service_date, sv.feed_version, cd.service_id, cd.exception_type
    from sv
    inner join {{ ref('stg_calendar_dates') }} as cd
        on cd.feed_version = sv.feed_version
        and cd.service_date = sv.service_date
),

active as (
    (
        select service_date, feed_version, service_id from regular
        union distinct
        select service_date, feed_version, service_id from exceptions where exception_type = 1
    )
    except distinct
    select service_date, feed_version, service_id from exceptions where exception_type = 2
)

select
    a.service_date,
    a.feed_version,
    t.trip_id,
    t.route_id,
    -- Each route has more than one route_id (for example 10 and 10-376-1), so measure by the
    -- number riders see. Falls back to the id if the route is missing from routes.txt.
    coalesce(r.route_short_name, t.route_id) as route_short_name,
    r.route_type
from active as a
inner join {{ ref('stg_trips') }} as t
    on t.feed_version = a.feed_version
    and t.service_id = a.service_id
left join {{ ref('stg_routes') }} as r
    on r.feed_version = t.feed_version
    and r.route_id = t.route_id
