{# A column the GTFS feed may or may not include. Returns the cast column, or a typed NULL. #}
{% macro optional_col(relation, column, type='string') %}
  {%- set names = [] -%}
  {%- if execute -%}
    {%- set names = adapter.get_columns_in_relation(relation) | map(attribute='name') | map('lower') | list -%}
  {%- endif -%}
  {%- if column | lower in names -%}
    safe_cast(nullif(trim({{ column }}), '') as {{ type }})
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
