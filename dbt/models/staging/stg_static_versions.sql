select distinct feed_version, fetched_date
from {{ source('raw', 'static_versions') }}
