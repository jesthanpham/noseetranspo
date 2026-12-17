-- Each route mart has one row per route and period. A duplicate (for example a route name joined
-- twice) would double-count that route on the site and in the weekly rankings.
select 'route_daily' as model, cast(service_date as string) as period, route_short_name, count(*) as n
from {{ ref('route_daily') }}
group by service_date, route_short_name
having count(*) > 1

union all

select 'route_weekly', cast(week_start as string), route_short_name, count(*)
from {{ ref('route_weekly') }}
group by week_start, route_short_name
having count(*) > 1

union all

select 'route_hour', cast(scheduled_hour as string), route_short_name, count(*)
from {{ ref('route_hour') }}
group by scheduled_hour, route_short_name
having count(*) > 1
