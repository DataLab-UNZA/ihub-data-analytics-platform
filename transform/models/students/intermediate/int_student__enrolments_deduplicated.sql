-- One row per student and academic period (ADR-022). The extracts overlap: one is wholly
-- contained in another, taken at a different moment. The most advanced registration status
-- wins, then the record from the larger extract, then the first row, so the choice never
-- changes between builds.

with sized as (

    select *, count(*) over (partition by source_file) as source_file_rows
    from {{ ref('stg_unza_sis__enrolments') }}

),

ranked as (

    select
        *,
        count(*) over (partition by anon_id, period_code) as n_source_rows,
        count(distinct registration_status) over (partition by anon_id, period_code) > 1
            as statuses_disagree,
        row_number() over (
            partition by anon_id, period_code
            order by
                case registration_status
                    when 'Registered' then 1
                    when 'Awaiting Approval' then 2
                    when 'Awaiting Student Input' then 3
                    when 'Awaiting Payment' then 4
                    else 5
                end,
                source_file_rows desc,
                source_file,
                source_row
        ) as pick
    from sized

)

select * exclude (pick, source_file_rows)
from ranked
where pick = 1
