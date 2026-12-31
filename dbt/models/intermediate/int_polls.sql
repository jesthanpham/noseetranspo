-- One row per poll of each feed, under the Ottawa date it was made on, and whether it told us anything.
--
-- A feed can answer on time with no buses in it. That happened on 2026-12-18 at 00:53 and 00:54, and the
-- buses were back a minute later. So a vehicle poll is also no good when it has under a quarter of the
-- buses the schedule has out at that minute. On Dec 17 to 30, 2026 every other poll had at least as many
-- buses as trips due, day and night, so nothing normal comes near a quarter. Smaller drops are not judged:
-- none has been seen, and on a day like a snowstorm half the buses could really be missing. With fewer
-- than 5 trips due, an empty feed can be a quiet night and is left alone.
--
-- Trip updates have no such number to go by, but the feed is never empty (14 at the least, at 3 a.m.).
-- Polls loaded before anything was counted have no count, and are not taken as empty.
with polls as (
    select
        feed,
        polled_at,
        date(polled_at, 'America/Toronto') as service_date,
        logical_or(is_fresh) as is_fresh,
        max(records) as records
    from {{ ref('stg_polls') }}
    group by feed, polled_at
),

trips as (
    select min(scheduled_at) as starts_at, max(scheduled_at) as ends_at
    from {{ ref('int_scheduled_timepoints') }}
    where coalesce(route_type, 3) != 0
    group by service_date, trip_id
),

-- Trips under way, as a running total of starts and ends. Each day begins with the trips that are still
-- out from the evening before.
changes as (
    select date(starts_at, 'America/Toronto') as on_date, starts_at as t, 1 as change from trips
    union all
    select date(ends_at, 'America/Toronto'), timestamp_add(ends_at, interval 1 second), -1 from trips
    union all
    select
        date(ends_at, 'America/Toronto'),
        {{ local_midnight("date(ends_at, 'America/Toronto')") }},
        1
    from trips
    where date(ends_at, 'America/Toronto') > date(starts_at, 'America/Toronto')
),

timeline as (
    select on_date, t, change, cast(null as string) as feed from changes
    union all
    select service_date, polled_at, 0, feed from polls
),

running as (
    select
        feed,
        t as polled_at,
        sum(change) over (partition by on_date order by t range unbounded preceding) as trips_due
    from timeline
)

select
    p.service_date,
    p.feed,
    p.polled_at,
    p.records,
    r.trips_due,
    p.is_fresh and case
        when p.records is null then true
        when p.feed = 'vehicle_positions' then r.trips_due < 5 or p.records >= 0.25 * r.trips_due
        else p.records > 0
    end as is_good
from polls as p
inner join running as r on r.feed = p.feed and r.polled_at = p.polled_at
