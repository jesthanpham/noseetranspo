-- safe: the loader rejects a malformed date, but one that got in must not stop every build. It becomes
-- null, and staging.yml tests for that.
select
    feed_version,
    service_id,
    monday = '1' as monday,
    tuesday = '1' as tuesday,
    wednesday = '1' as wednesday,
    thursday = '1' as thursday,
    friday = '1' as friday,
    saturday = '1' as saturday,
    sunday = '1' as sunday,
    safe.parse_date('%Y%m%d', start_date) as start_date,
    safe.parse_date('%Y%m%d', end_date) as end_date
from {{ source('raw', 'static_calendar') }}
