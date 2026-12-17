select 'network_daily' as model, service_date
from {{ ref('network_daily') }}
where pct_on_time not between 0 and 1
    or ghost_pct not between 0 and 1
    or canceled_pct not between 0 and 1
    or avg_min_late < 0

union all

select 'route_daily', service_date
from {{ ref('route_daily') }}
where pct_on_time not between 0 and 1
    or avg_min_late < 0
