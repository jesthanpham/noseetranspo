-- Trips with no trace jumped: more than 3 times the usual share, and at least 1 point above it. Usual
-- is the median of up to 14 days before. It can be a truly bad day (a snowstorm), or a bug: on
-- 2026-12-24 a schedule change made it 2.1% against a usual 0.5%, and most of those trips had run.
-- Look before trusting the day.
{{ data_alert() }}
with days as (
    select service_date, ghost_trips, ghost_pct from {{ ref('ghost_trips_daily') }}
),

ranked as (
    select
        d.service_date,
        d.ghost_trips,
        d.ghost_pct,
        b.ghost_pct as before_pct,
        row_number() over (partition by d.service_date order by b.ghost_pct, b.service_date) as n,
        count(*) over (partition by d.service_date) as days_before
    from days as d
    inner join days as b
        on b.service_date < d.service_date
        and b.service_date >= date_sub(d.service_date, interval 14 day)
    where d.service_date >= date_sub(current_date('America/Toronto'), interval {{ var('lookback_days') }} day)
),

usual as (
    select service_date, ghost_trips, ghost_pct, avg(before_pct) as usual_pct
    from ranked
    -- The middle day, or the middle two.
    where days_before >= 3 and 2 * n between days_before and days_before + 2
    group by service_date, ghost_trips, ghost_pct
)

select * from usual
where ghost_pct > 3 * usual_pct and ghost_pct >= usual_pct + 0.01
