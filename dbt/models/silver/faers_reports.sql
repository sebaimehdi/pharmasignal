{{ config(indexes=[{'columns': ['safetyreportid'], 'unique': true}]) }}

-- Une ligne par déclaration, avec les informations patient et gravité décodées.
-- Codes openFDA : serious 1 = grave ; patientsex 1 = homme, 2 = femme ;
-- patientonsetageunit 800 = décennie, 801 = an, 802 = mois, 803 = semaine, 804 = jour, 805 = heure ;
-- primarysource.qualification 1 = médecin, 2 = pharmacien, 3 = autre professionnel, 4 = avocat, 5 = consommateur.
--
-- PERFORMANCE : le JSON d'une déclaration est stocké compressé (TOAST). Chaque `payload ->> 'champ'`
-- le décompresse ENTIÈREMENT. Lire 13 champs = 13 décompressions par ligne (349 s sur 123 000 lignes).
-- `jsonb_to_record` extrait tous les champs en UNE seule décompression.

with src as (
    select
        r.safetyreportid,
        r.safetyreportversion,
        r.receivedate,
        j.*
    from {{ source('bronze', 'faers_raw') }} r
    cross join lateral jsonb_to_record(r.payload) as j(
        occurcountry               text,
        serious                    text,
        seriousnessdeath           text,
        seriousnesshospitalization text,
        seriousnesslifethreatening text,
        seriousnessdisabling       text,
        primarysource              jsonb,
        patient                    jsonb
    )
),

decoded as (
    select
        s.safetyreportid,
        s.safetyreportversion,
        s.receivedate,
        extract(year from s.receivedate)::int                as receive_year,
        s.occurcountry                                       as occur_country,
        coalesce(s.serious = '1', false)                     as is_serious,
        coalesce(s.seriousnessdeath = '1', false)            as is_death,
        coalesce(s.seriousnesshospitalization = '1', false)  as is_hospitalization,
        coalesce(s.seriousnesslifethreatening = '1', false)  as is_life_threatening,
        coalesce(s.seriousnessdisabling = '1', false)        as is_disabling,
        case s.primarysource ->> 'qualification'
            when '1' then 'medecin' when '2' then 'pharmacien'
            when '3' then 'autre_professionnel' when '4' then 'avocat'
            when '5' then 'consommateur' end                 as reporter_type,
        -- `patient` est déjà décompressé en mémoire : ce second extracteur ne coûte presque rien
        p.patientsex, p.patientonsetage, p.patientonsetageunit, p.patientweight
    from src s
    cross join lateral jsonb_to_record(s.patient) as p(
        patientsex          text,
        patientonsetage     text,
        patientonsetageunit text,
        patientweight       text
    )
),

with_age as (
    select
        *,
        case when patientonsetage ~ '^[0-9]+(\.[0-9]+)?$' then
            round(patientonsetage::numeric * case patientonsetageunit
                when '800' then 10 when '801' then 1 when '802' then 1 / 12.0
                when '803' then 1 / 52.0 when '804' then 1 / 365.0 when '805' then 1 / 8760.0
            end, 1)
        end as age_years
    from decoded
)

select
    safetyreportid,
    safetyreportversion,
    receivedate,
    receive_year,
    occur_country,
    is_serious,
    is_death,
    is_hospitalization,
    is_life_threatening,
    is_disabling,
    reporter_type,
    case patientsex when '1' then 'M' when '2' then 'F' end                      as patient_sex,
    -- Âge ramené en années ; valeurs aberrantes (hors 0-120 ans) mises à NULL
    case when age_years between 0 and 120 then age_years end                     as patient_age_years,
    case when patientweight ~ '^[0-9]+(\.[0-9]+)?$' then patientweight::numeric end as patient_weight_kg
from with_age
