{{ config(materialized='table') }}

-- Détection des signaux par disproportionnalité (méthode de référence en pharmacovigilance).
--
-- Tableau de contingence pour une molécule m et un effet e :
--                         effet e     autres effets
--   molécule m               a              b
--   autres médicaments       c              d
--
-- PRR (Proportional Reporting Ratio) = [a / (a+b)] / [c / (c+d)]
-- ROR (Reporting Odds Ratio)        = (a·d) / (b·c), IC 95 % = exp(ln ROR ± 1,96·√(1/a+1/b+1/c+1/d))
-- χ² de Yates                        = N·(|ad − bc| − N/2)² / [(a+b)(c+d)(a+c)(b+d)]
-- Critère d'Evans (2001) : a ≥ 3, PRR ≥ 2 et χ² ≥ 4  -> signal.

with counts as (
    select scope, reaction_pt, n::double precision as n
    from {{ source('bronze', 'openfda_counts') }}
),
molecule as (
    select scope as faers_name, reaction_pt, n as a from counts
    where scope <> 'ALL' and reaction_pt <> '__total__'
),
molecule_total as (
    select scope as faers_name, n as n_drug from counts
    where scope <> 'ALL' and reaction_pt = '__total__'
),
background as (
    select reaction_pt, n as n_event from counts
    where scope = 'ALL' and reaction_pt <> '__total__'
),
total as (
    select n as n_total from counts where scope = 'ALL' and reaction_pt = '__total__'
),
table_2x2 as (
    select
        m.faers_name,
        m.reaction_pt,
        m.a,
        t.n_drug - m.a                      as b,
        bg.n_event - m.a                    as c,
        tt.n_total - t.n_drug - (bg.n_event - m.a) as d,
        tt.n_total                          as n
    from molecule m
    join molecule_total t using (faers_name)
    join background bg using (reaction_pt)
    cross join total tt
),
indicateurs as (
    select
        *,
        (a / (a + b)) / (c / (c + d))                                           as prr,
        (a * d) / (b * c)                                                       as ror,
        sqrt(1 / a + 1 / b + 1 / c + 1 / d)                                     as se_ln_ror,
        n * power(greatest(abs(a * d - b * c) - n / 2, 0), 2)
            / ((a + b) * (c + d) * (a + c) * (b + d))                           as chi2
    from table_2x2
    where a > 0 and b > 0 and c > 0 and d > 0
)

select
    faers_name,
    reaction_pt,
    a::bigint                                         as n_cas,
    (a + b)::bigint                                   as n_declarations_molecule,
    round(prr::numeric, 2)                            as prr,
    round(ror::numeric, 2)                            as ror,
    round(exp(ln(ror) - 1.96 * se_ln_ror)::numeric, 2) as ror_ic95_bas,
    round(exp(ln(ror) + 1.96 * se_ln_ror)::numeric, 2) as ror_ic95_haut,
    round(chi2::numeric, 1)                           as chi2,
    (a >= 3 and prr >= 2 and chi2 >= 4)               as est_signal,
    -- Priorisation (règle du projet) : au moins 5 cas ET borne basse de l'IC du ROR > 2,
    -- c.-à-d. un excès de déclarations statistiquement solide, pas seulement significatif.
    (a >= 5 and prr >= 2 and chi2 >= 4
        and exp(ln(ror) - 1.96 * se_ln_ror) > 2)      as est_signal_fort
from indicateurs
