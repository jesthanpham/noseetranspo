-- An arrival more than 3 hours off schedule almost certainly matched the wrong trip.
{{ config(severity='warn') }}
select * from {{ ref('int_stop_lateness') }}
where abs(lateness_s) >= 3 * 3600
