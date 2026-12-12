-- The student mart (ADR-022): one row per student and academic period. Lives only in the
-- private student database; the API reads it and returns totals, never rows.

select
    md5(anon_id || '|' || period_code) as enrolment_key,
    anon_id,
    period_code,
    academic_year,
    semester,
    academic_period,
    gender,
    birth_year,
    academic_year - birth_year as age,
    case
        when birth_year is null then 'Unknown'
        when academic_year - birth_year < 25 then 'Under 25'
        when academic_year - birth_year < 30 then '25 to 29'
        when academic_year - birth_year < 40 then '30 to 39'
        when academic_year - birth_year < 50 then '40 to 49'
        else '50 and over'
    end as age_band,
    year_of_study,
    school_code,
    school_id,
    school_name,
    programme_name,
    study_level,
    study_level <> 'Undergraduate' and study_level <> 'Diploma or certificate'
        and study_level <> 'Other' as is_postgraduate,
    major_name,
    minor_name,
    registration_status,
    is_registered,
    sponsor,
    sponsor_group,
    nationality,
    is_international,
    progression_note,
    category,
    study_mode,
    is_repeat_year,
    is_birth_year_invalid,
    n_source_rows,
    statuses_disagree
from {{ ref('int_student__enrolments_deduplicated') }}
