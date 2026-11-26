{{ config(indexes=[{'columns': ['safetyreportid'], 'unique': false}]) }}

-- Rattache chaque médicament déclaré à une molécule du portefeuille.
-- Règle : un nom générique FDA contient la molécule en MOT ENTIER
--   "METFORMIN HYDROCHLORIDE"                 -> METFORMIN (mono-substance)
--   "SITAGLIPTIN AND METFORMIN HYDROCHLORIDE" -> METFORMIN (association, signalée)
--   "DEXIBUPROFEN"                            -> rien pour IBUPROFEN (mot entier)

with matches as (
    select
        d.safetyreportid,
        d.drug_seq,
        d.drug_role,
        d.rechallenge,
        p.faers_name,
        bool_or(g ~ '( AND |/|,|\+)')        as is_combination
    from {{ ref('faers_drugs') }} d
    cross join lateral unnest(d.generic_names) as g
    join {{ source('ref', 'portfolio') }} p
      on g ~ ('(^|[^A-Z])' || p.faers_name || '([^A-Z]|$)')
    group by 1, 2, 3, 4, 5
)

select * from matches
