select
    service_date,
    feed,
    polled_at,
    feed_ts,
    -- A poll is fresh if the feed itself was generated within 3 minutes of our request. A feed stuck
    -- on an old snapshot keeps "succeeding" but tells us nothing, so stale polls count as gaps.
    feed_ts is not null and timestamp_diff(polled_at, feed_ts, second) <= 180 as is_fresh
from {{ source('raw', 'polls') }}
