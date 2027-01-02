-- The weekdays behind the runtimes and schedule adherence on /ops: the most recent ops_window_days days,
-- within the last ops_lookback_days, that are Monday to Friday, not a holiday or school break, complete,
-- and whose trips could be matched to the schedule. A day that isn't in network_daily doesn't qualify.
--
-- ops_extra_days (a list of YYYY-MM-DD) is for previews only. It lets a day past the excluded list and
-- nothing else.
{%- set extra_days = var('ops_extra_days', []) or [] %}
select c.service_date
from {{ ref('int_day_completeness') }} as c
inner join {{ ref('network_daily') }} as n on n.service_date = c.service_date
left join {{ ref('ops_excluded_days') }} as x
    on c.service_date between x.from_date and x.to_date
    {%- if extra_days %}
    and c.service_date not in ({% for day in extra_days %}date '{{ day }}'{{ ', ' if not loop.last }}{% endfor %})
    {%- endif %}
where x.from_date is null
    and {{ in_ops_range('c.service_date') }}
    and extract(dayofweek from c.service_date) between 2 and 6
    and c.complete
    and n.trip_counts_reliable
order by c.service_date desc
limit {{ var('ops_window_days') }}
