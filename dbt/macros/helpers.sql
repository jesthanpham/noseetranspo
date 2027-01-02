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

{# The days an incremental run rebuilds: the last lookback_days, or everything from `rebuild_from`
   (YYYY-MM-DD) when a past day was reloaded. True for every day on a first build or a full refresh. #}
{% macro in_rebuild_window(date_col) -%}
  {%- if is_incremental() -%}
    {{ date_col }} >= least(
        date_sub(current_date('America/Toronto'), interval {{ var('lookback_days') }} day),
        coalesce(safe_cast('{{ var("rebuild_from", "") }}' as date), current_date('America/Toronto'))
    )
  {%- else -%}
    true
  {%- endif -%}
{%- endmacro %}

{# Keeps an incremental run to the schedule versions its days use, which can be older than the days. The big
   raw schedule tables are partitioned by fetched_date, but BigQuery only skips partitions, and lowers the
   estimate it holds against the 10 GB limit, for dates written into the query. A join or a subquery on
   the column reads everything. So the dates are looked up first. That needs int_static_version, which is
   built earlier in the same run. Null covers rows loaded before the tables were partitioned, and then
   nothing is skipped. Without a warehouse (dbt parse) or an earlier build there is no filter. #}
{% macro schedule_in_use(static_version, static_versions) -%}
  {%- if execute and is_incremental() -%}
    {%- set in_use %}
      select distinct v.fetched_date
      from {{ static_version }} as d
      inner join {{ static_versions }} as v on v.feed_version = d.feed_version
      where {{ in_rebuild_window('d.service_date') }}
      order by v.fetched_date
    {% endset -%}
    {%- set found = run_query(in_use).columns -%}
    (fetched_date is null
    {%- if found and found[0].values() %} or fetched_date in (
      {%- for day in found[0].values() %}date '{{ day }}'{{ ', ' if not loop.last }}{% endfor -%}
    ){% endif %})
  {%- else -%}
    true
  {%- endif -%}
{%- endmacro %}

{# For a post_hook. An incremental run replaces the days it has rows for. A day that had rows and now has none
   would keep the old ones, so days in the window without a scheduled trip are removed. #}
{% macro drop_days_without_trips(buses_only=false) %}
  delete from {{ this }}
  where {{ in_rebuild_window('service_date') }}
    and service_date not in (
        select service_date from {{ ref('int_scheduled_trips') }}
        where service_date is not null {{ 'and coalesce(route_type, 3) != 0' if buses_only }}
    )
{% endmacro %}

{# For tests that say a recent day looks wrong. A warning in dbt build, so the site still updates. The
   last step of daily.yml runs them again with alert=true, where they fail the run and GitHub emails.
   Each looks at the last lookback_days days, so a day that was loaded late is still checked and an old
   problem stops emailing by itself. #}
{% macro data_alert() %}
  {{ config(severity=('error' if var('alert', false) else 'warn'), tags=['alert']) }}
{% endmacro %}

{# The day the weekday window of /ops counts back from: today, or `ops_as_of` (YYYY-MM-DD) for a preview of
   a past date. Nothing else may use ops_as_of. #}
{% macro ops_today() -%}
  {%- if var('ops_as_of', '') -%} date '{{ var("ops_as_of", "") }}'
  {%- else -%} current_date('America/Toronto')
  {%- endif -%}
{%- endmacro %}

{# The fixed range the /ops rollups read. Written as plain dates so BigQuery skips the other partitions. #}
{% macro in_ops_range(date_col) -%}
  {{ date_col }} >= date_sub({{ ops_today() }}, interval {{ var('ops_lookback_days') }} day)
    and {{ date_col }} < {{ ops_today() }}
{%- endmacro %}

{# The routes on /ops, as a quoted list. #}
{% macro ops_route_list() -%}
  {%- for route in var('ops_routes') %}'{{ route }}'{{ ', ' if not loop.last }}{% endfor -%}
{%- endmacro %}
