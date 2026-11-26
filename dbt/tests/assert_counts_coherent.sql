-- Test métier : les sous-comptages ne peuvent pas dépasser le nombre total de cas.
select *
from {{ ref('molecule_event_counts') }}
where n_serious > n_cases
   or n_deaths > n_serious
   or n_rechallenge_positive > n_cases
   or n_cases_mono > n_cases
