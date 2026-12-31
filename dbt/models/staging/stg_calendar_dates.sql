-- safe: the loader rejects a malformed date, but one that got in must not stop every build. It becomes
-- null, and staging.yml tests for that.
select
    feed_version,
    service_id,
    safe.parse_date('%Y%m%d', date) as service_date,
    safe_cast(exception_type as int64) as exception_type
from {{ source('raw', 'static_calendar_dates') }}
