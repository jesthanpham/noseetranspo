-- Every service day we have collector data for.
select distinct service_date from {{ ref('stg_polls') }}
