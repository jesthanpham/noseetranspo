-- Warns when yesterday's collection had gaps big enough to mark the day incomplete.
{{ config(severity='warn') }}
select * from {{ ref('int_day_completeness') }}
where service_date = date_sub(current_date('America/Toronto'), interval 1 day)
    and not complete
