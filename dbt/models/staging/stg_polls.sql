{% set rel = source('raw', 'polls') %}
select
    -- The day the poll was loaded with. Each day also has the polls up to 06:00 the next morning, so the
    -- early ones are here twice. int_polls has each poll once.
    service_date,
    feed,
    polled_at,
    feed_ts,
    -- A poll is fresh if the feed itself was generated within 3 minutes of our request. A feed stuck
    -- on an old snapshot keeps "succeeding" but tells us nothing, so stale polls count as gaps.
    feed_ts is not null and timestamp_diff(polled_at, feed_ts, second) <= 180 as is_fresh,
    -- Vehicles on a trip, or trip updates. Null for days loaded before this was counted.
    {{ optional_col(rel, 'records', 'int64', text=false) }} as records
from {{ rel }}
