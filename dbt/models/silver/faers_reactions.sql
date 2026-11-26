{{ config(indexes=[{'columns': ['safetyreportid'], 'unique': false}]) }}

-- Une ligne par effet indésirable déclaré.
-- Les effets sont des « Preferred Terms » MedDRA (terminologie médicale internationale), en anglais.
-- reactionoutcome : 1 = guéri, 2 = en voie de guérison, 3 = non guéri, 4 = guéri avec séquelles,
--                   5 = décès, 6 = inconnu.

select distinct on (r.safetyreportid, lower(trim(e.reaction ->> 'reactionmeddrapt')))
    r.safetyreportid,
    lower(trim(e.reaction ->> 'reactionmeddrapt'))                   as reaction_pt,
    case e.reaction ->> 'reactionoutcome'
        when '1' then 'gueri' when '2' then 'en_guerison' when '3' then 'non_gueri'
        when '4' then 'sequelles' when '5' then 'deces' when '6' then 'inconnu'
    end                                                              as outcome
from {{ source('bronze', 'faers_raw') }} r
cross join lateral jsonb_array_elements(coalesce(r.payload -> 'patient' -> 'reaction', '[]'::jsonb)) as e(reaction)
where nullif(trim(e.reaction ->> 'reactionmeddrapt'), '') is not null
order by r.safetyreportid, lower(trim(e.reaction ->> 'reactionmeddrapt')), e.reaction ->> 'reactionoutcome'
