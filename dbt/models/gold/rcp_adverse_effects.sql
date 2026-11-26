-- Rubrique 4.8 « Effets indésirables » de référence par molécule.
-- Le RCP d'un générique reprenant celui du médicament de référence, on garde
-- le texte le plus complet (le plus long) disponible pour chaque molécule.

select distinct on (d.faers_name)
    d.faers_name,
    d.cis,
    d.source,
    d.url,
    s.char_count,
    s.content as effets_indesirables
from {{ source('bronze', 'rcp_documents') }} d
join {{ source('silver_sql', 'rcp_sections') }} s
  on s.cis = d.cis and s.section_code = '4.8'
order by d.faers_name, s.char_count desc
