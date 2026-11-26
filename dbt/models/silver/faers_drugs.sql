{{ config(indexes=[{'columns': ['safetyreportid'], 'unique': false}]) }}

-- Une ligne par médicament cité dans une déclaration (un patient peut en prendre plusieurs).
-- drugcharacterization : 1 = suspect, 2 = concomitant, 3 = interaction.
-- drugrecurreadministration : 1 = l'effet est réapparu à la réintroduction, 2 = non, 3 = inconnu.

select
    r.safetyreportid,
    d.ord::int                                                       as drug_seq,
    upper(trim(d.drug ->> 'medicinalproduct'))                       as medicinal_product,
    case d.drug ->> 'drugcharacterization'
        when '1' then 'suspect' when '2' then 'concomitant' when '3' then 'interaction'
    end                                                              as drug_role,
    nullif(trim(d.drug ->> 'drugindication'), '')                    as indication,
    case d.drug ->> 'drugrecurreadministration'
        when '1' then 'oui' when '2' then 'non' when '3' then 'inconnu'
    end                                                              as rechallenge,
    -- noms génériques normalisés par la FDA, ex. {"METFORMIN HYDROCHLORIDE"}
    array(
        select upper(trim(g))
        from jsonb_array_elements_text(coalesce(d.drug -> 'openfda' -> 'generic_name', '[]'::jsonb)) as g
    )                                                                as generic_names
from {{ source('bronze', 'faers_raw') }} r
cross join lateral jsonb_array_elements(coalesce(r.payload -> 'patient' -> 'drug', '[]'::jsonb))
    with ordinality as d(drug, ord)
