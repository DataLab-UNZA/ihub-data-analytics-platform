-- One row per row of the anonymised SIS extracts (ADR-022), cleaned and typed. A student
-- can appear in more than one extract; int_student__enrolments_deduplicated keeps one.
--
-- Cleaning: codes upper-cased and trimmed; gender M/F (anything else unknown); birth years
-- outside 1930 to 15 years before the period are treated as unknown and flagged; the level
-- of study comes from the programme name; sponsors are grouped; missing status and sponsor
-- become "Not recorded".

with latest as (

    {{ latest_delivery(source('raw_unza_sis', 'records')) }}

),

fields as (

    select
        record_id,
        trim(payload ->> '$.AnonId') as anon_id,
        try_cast(try_cast(payload ->> '$.BirthYear' as double) as integer) as birth_year_raw,
        upper(trim(payload ->> '$.Gender')) as gender_raw,
        try_cast(try_cast(payload ->> '$."Academic Year"' as double) as integer) as period_code,
        try_cast(regexp_extract(payload ->> '$."Year Of Study"', '(\d+)', 1) as integer)
            as year_of_study,
        upper(trim(payload ->> '$.School')) as school_code,
        upper(trim(regexp_replace(payload ->> '$.Program', '\s+', ' ', 'g'))) as programme_name,
        upper(trim(regexp_replace(
            regexp_replace(payload ->> '$.MajorDescription', '\s*-\s*', ' ', 'g'), '\s+', ' ', 'g'
        ))) as major_name,
        nullif(upper(trim(regexp_replace(payload ->> '$.MinorDescription', '\s+', ' ', 'g'))), '')
            as minor_name,
        nullif(trim(payload ->> '$.Status'), '') as status_raw,
        nullif(upper(trim(payload ->> '$.Sponsor')), '') as sponsor,
        nullif(upper(trim(payload ->> '$.Nationality')), '') as nationality,
        nullif(upper(trim(payload ->> '$.Comment')), '') as comment_raw,
        nullif(upper(trim(payload ->> '$.Category')), '') as category,
        nullif(upper(trim(payload ->> '$.Mode')), '') as mode_raw,
        payload ->> '$._file' as source_file,
        try_cast(payload ->> '$._row' as integer) as source_row,
        fetched_at
    from latest

),

typed as (

    select
        *,
        period_code // 10 as academic_year,
        period_code % 10 as semester,
        case when gender_raw in ('M', 'F') then gender_raw end as gender,
        case
            when birth_year_raw between 1930 and (period_code // 10) - 15 then birth_year_raw
        end as birth_year
    from fields
    where anon_id is not null and anon_id <> '' and period_code is not null

)

select
    t.record_id,
    t.anon_id,
    t.period_code,
    t.academic_year,
    t.semester,
    t.academic_year || ' semester ' || t.semester as academic_period,
    t.gender,
    t.birth_year,
    t.birth_year_raw is not null and t.birth_year is null as is_birth_year_invalid,
    t.year_of_study,
    t.school_code,
    s.org_unit_id as school_id,
    coalesce(u.org_unit_name, 'Unmapped school (' || coalesce(t.school_code, 'blank') || ')')
        as school_name,
    t.programme_name,
    case
        when t.programme_name like 'DOCTOR OF%' or t.programme_name like 'PHD%' then 'Doctorate'
        when t.programme_name like '%MASTER%' then 'Masters'
        when t.programme_name like 'POSTGRADUATE DIPLOMA%' or t.programme_name like 'PG DIP%'
            then 'Postgraduate diploma'
        when t.programme_name like 'BACHELOR%' then 'Undergraduate'
        when t.programme_name like 'DIPLOMA%' or t.programme_name like 'CERTIFICATE%'
            then 'Diploma or certificate'
        else 'Other'
    end as study_level,
    t.major_name,
    t.minor_name,
    coalesce(t.status_raw, 'Not recorded') as registration_status,
    t.status_raw = 'Registered' as is_registered,
    coalesce(t.sponsor, 'NOT RECORDED') as sponsor,
    case
        when t.sponsor is null then 'Not recorded'
        when t.sponsor = 'SELF-SPONSORED' then 'Self-sponsored'
        when t.sponsor like 'TUITION WAIVER%' or t.sponsor like 'UNZA%' then 'UNZA waiver or benefit'
        when t.sponsor like 'GRZ%' or t.sponsor like '%MINISTRY%' or t.sponsor like '%HELBS%'
            then 'Government of Zambia'
        when t.sponsor like '%GOVERNMENT%' then 'Foreign government'
        else 'Other sponsor'
    end as sponsor_group,
    t.nationality,
    t.nationality is not null and t.nationality <> 'ZAMBIAN' as is_international,
    t.comment_raw as progression_note,
    t.category,
    t.mode_raw as study_mode,
    t.mode_raw = 'REPEAT YEAR' as is_repeat_year,
    t.source_file,
    t.source_row,
    t.fetched_at
from typed as t
left join {{ ref('sis_school_codes') }} as s on s.school_code = t.school_code
left join {{ ref('unza_org_units') }} as u on u.org_unit_id = s.org_unit_id
