{{ config(materialized='view') }}

-- Vue finale pour le pharmacologue : chaque signal, qualifié par comparaison avec le RCP.
-- Priorité 1 = effet NON retrouvé dans le RCP (potentiellement nouveau) : à examiner en premier.

select
    s.faers_name,
    s.reaction_pt,
    s.n_cas,
    s.prr,
    s.ror,
    s.ror_ic95_bas,
    s.ror_ic95_haut,
    s.chi2,
    s.est_signal_fort,
    coalesce(q.statut, 'non_qualifie')                as statut_rcp,
    q.similarite,
    q.section_code                                    as rubrique_rcp,
    q.passage                                         as extrait_rcp,
    case coalesce(q.statut, 'non_qualifie')
        when 'non_retrouve' then 1
        when 'a_verifier'   then 2
        when 'non_qualifie' then 2
        else 3
    end                                               as priorite
from {{ ref('signals') }} s
left join {{ source('ia', 'signal_rcp_check') }} q using (faers_name, reaction_pt)
where s.est_signal
