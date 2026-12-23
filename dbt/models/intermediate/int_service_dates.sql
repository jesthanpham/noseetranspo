-- Every day from the first poll to yesterday, so a day with no polls at all still appears
-- (as incomplete, with zero uptime) instead of silently disappearing. Yesterday joins at 6 a.m.: its
-- late-night trips run until then, so before that it isn't loaded yet and would look like an outage.
select service_date
from unnest(generate_date_array(
    (select min(service_date) from {{ ref('stg_polls') }}),
    date_sub(date(datetime_sub(current_datetime('America/Toronto'), interval 6 hour)), interval 1 day)
)) as service_date
