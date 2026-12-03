-- At least 80% of recent arrivals should match a scheduled timepoint. A lower rate means the
-- realtime and static feeds disagree (wrong schedule version, changed stop sequences).
{{ config(severity='warn') }}
with recent as (
    select
        a.service_date,
        count(*) as arrivals,
        countif(l.trip_id is not null) as matched
    from {{ ref('stg_arrivals') }} as a
    left join {{ ref('int_stop_lateness') }} as l
        on l.service_date = a.service_date
        and l.trip_id = a.trip_id
        and l.stop_sequence = a.stop_sequence
    where a.service_date >= date_sub(current_date('America/Toronto'), interval 7 day)
    group by a.service_date
)
select * from recent where safe_divide(matched, arrivals) < 0.8
