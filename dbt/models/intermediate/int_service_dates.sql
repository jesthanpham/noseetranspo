-- Every day from the first poll to yesterday, so a day with no polls at all still appears
-- (as incomplete, with zero uptime) instead of silently disappearing.
select service_date
from unnest(generate_date_array(
    (select min(service_date) from {{ ref('stg_polls') }}),
    date_sub(current_date('America/Toronto'), interval 1 day)
)) as service_date
