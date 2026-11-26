-- Test métier : chaque molécule dont on a ingéré les déclarations doit avoir des cas « suspect ».
-- (Une molécule ingérée sans aucun cas trahirait un problème de rattachement des noms FDA.)
with ingested as (
    select distinct split_part(split_part(source_object, 'generic_name=', 2), '/', 1) as faers_name
    from {{ source('bronze', 'faers_raw') }}
)
select i.faers_name
from ingested i
left join (select distinct faers_name from {{ ref('molecule_event_cases') }}) c using (faers_name)
where c.faers_name is null
