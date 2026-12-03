-- O-Train lines, measured like buses (arrival vs schedule).
-- If the static GTFS turns out to give the O-Train as "every N minutes" frequencies, replace this
-- with a gaps-between-trains measure (see the design doc).
select *
from {{ ref('route_daily') }}
where route_id in (
    {%- for r in var('otrain_route_ids') %}'{{ r }}'{% if not loop.last %}, {% endif %}{% endfor -%}
)
