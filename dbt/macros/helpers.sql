{# A column the table may not have: GTFS files leave some out, and a new raw column only appears with the
   first load. Returns the cast column, or a typed NULL. GTFS columns are text, where blank means null. #}
{% macro optional_col(relation, column, type='string', text=true) %}
  {%- set names = [] -%}
  {%- if execute -%}
    {%- set names = adapter.get_columns_in_relation(relation) | map(attribute='name') | map('lower') | list -%}
  {%- endif -%}
  {%- if column | lower in names -%}
    {%- if text -%}
    safe_cast(nullif(trim({{ column }}), '') as {{ type }})
    {%- else -%}
    {{ column }}
    {%- endif -%}
  {%- else -%}
    cast(null as {{ type }})
  {%- endif -%}
{% endmacro %}

{# GTFS "HH:MM:SS" (hours may exceed 23) to seconds past the service day's noon-minus-12h. #}
{% macro gtfs_seconds(col) %}
  (safe_cast(split({{ col }}, ':')[safe_offset(0)] as int64) * 3600
   + safe_cast(split({{ col }}, ':')[safe_offset(1)] as int64) * 60
   + safe_cast(split({{ col }}, ':')[safe_offset(2)] as int64))
{% endmacro %}

{# GTFS times count from noon minus 12 hours, which differs from midnight on DST change days. #}
{% macro service_day_origin(date_col) %}
  timestamp_sub(timestamp(datetime({{ date_col }}, time(12, 0, 0)), 'America/Toronto'), interval 12 hour)
{% endmacro %}

{% macro local_midnight(date_col) %}
  timestamp(datetime({{ date_col }}, time(0, 0, 0)), 'America/Toronto')
{% endmacro %}

{# For tests that say a recent day looks wrong. A warning in dbt build, so the site still updates. The
   last step of daily.yml runs them again with alert=true, where they fail the run and GitHub emails.
   Each looks at the last lookback_days days, so a day that was loaded late is still checked and an old
   problem stops emailing by itself. #}
{% macro data_alert() %}
  {{ config(severity=('error' if var('alert', false) else 'warn'), tags=['alert']) }}
{% endmacro %}
