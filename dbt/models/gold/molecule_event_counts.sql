-- Agrégat par couple (molécule, effet) : le tableau d'entrée des calculs PRR / ROR (sprint 3).

select
    faers_name,
    reaction_pt,
    count(distinct safetyreportid)                                   as n_cases,
    count(distinct safetyreportid) filter (where is_serious)         as n_serious,
    count(distinct safetyreportid) filter (where is_death)           as n_deaths,
    count(distinct safetyreportid) filter (where rechallenge_positive) as n_rechallenge_positive,
    count(distinct safetyreportid) filter (where not via_combination) as n_cases_mono,
    min(receive_year)                                                as first_year,
    max(receive_year)                                                as last_year
from {{ ref('molecule_event_cases') }}
group by faers_name, reaction_pt
