{# Test générique : unicité d'une combinaison de colonnes (équivalent de dbt_utils, sans dépendance). #}
{% test dbt_utils_unique_combination(model, columns) %}
select {{ columns | join(', ') }}, count(*) as n
from {{ model }}
group by {{ columns | join(', ') }}
having count(*) > 1
{% endtest %}
