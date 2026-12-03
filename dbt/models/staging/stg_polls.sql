select service_date, feed, polled_at
from {{ source('raw', 'polls') }}
