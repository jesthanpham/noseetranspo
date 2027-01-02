-- Public holidays and school breaks, from the ops_excluded_days var. One row per stretch, both ends included.
{%- set stretches = var('ops_excluded_days') %}
{% for d in stretches %}
select
    date '{{ d["from"] }}' as from_date,
    date '{{ d["to"] }}' as to_date,
    '{{ d["reason"] | replace("'", "\\'") }}' as reason
{{ 'union all' if not loop.last }}
{% else %}
select date '1970-01-01' as from_date, date '1970-01-01' as to_date, '' as reason
from (select 1 as x)
where x = 0
{% endfor %}
