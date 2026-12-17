-- O-Train lines, measured like buses (arrival vs schedule). Rail is route_type 0 in routes.txt;
-- the real route_ids (1-373, 2-354, 4-354 and -1-1 variants) are not stable enough to list by hand.
-- The static GTFS has no frequencies.txt, so the O-Train runs on fixed times and this measure applies.
select *
from {{ ref('route_daily') }}
where route_type = 0
