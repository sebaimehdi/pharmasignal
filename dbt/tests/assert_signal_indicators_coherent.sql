-- Test métier : l'intervalle de confiance encadre le ROR, et un signal respecte le critère d'Evans.
select * from {{ ref('signals') }}
where ror_ic95_bas > ror or ror_ic95_haut < ror
   or (est_signal and (n_cas < 3 or prr < 2 or chi2 < 4))
