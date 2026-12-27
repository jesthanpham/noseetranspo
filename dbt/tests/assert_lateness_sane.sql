-- An arrival more than 3 hours off schedule almost certainly matched the wrong trip.
{{ data_alert() }}
select * from {{ ref('int_stop_lateness') }}
where abs(lateness_s) >= 3 * 3600
    and service_date >= date_sub(current_date('America/Toronto'), interval {{ var('lookback_days') }} day)
