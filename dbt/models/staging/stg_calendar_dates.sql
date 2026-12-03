select
    feed_version,
    service_id,
    parse_date('%Y%m%d', date) as service_date,
    safe_cast(exception_type as int64) as exception_type
from {{ source('raw', 'static_calendar_dates') }}
