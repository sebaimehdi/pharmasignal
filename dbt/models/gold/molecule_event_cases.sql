-- Base de la détection de signaux : un cas = (déclaration, molécule SUSPECTÉE, effet).
-- On ne garde que les rôles « suspect » et « interaction » : une molécule simplement
-- « concomitante » n'est pas mise en cause par le déclarant.
--
-- Optimisation : on agrège d'abord au niveau (déclaration, molécule) — quelques centaines de
-- milliers de lignes — AVANT de croiser avec les effets, au lieu de calculer des fenêtres
-- puis un DISTINCT sur des millions de lignes.

with suspect as (
    select
        safetyreportid,
        faers_name,
        bool_or(is_combination)       as via_combination,
        bool_or(rechallenge = 'oui')  as rechallenge_positive
    from {{ ref('faers_drug_molecules') }}
    where drug_role in ('suspect', 'interaction')
    group by safetyreportid, faers_name
)

select
    s.safetyreportid,
    s.faers_name,
    x.reaction_pt,
    r.receive_year,
    r.is_serious,
    r.is_death,
    s.via_combination,
    s.rechallenge_positive
from suspect s
join {{ ref('faers_reactions') }} x using (safetyreportid)
join {{ ref('faers_reports') }} r using (safetyreportid)
