-- 002 : portefeuille de référence + correspondance FAERS <-> BDPM <-> CIS

CREATE EXTENSION IF NOT EXISTS unaccent;

-- Portefeuille surveillé (alimenté depuis config/portfolio.yaml)
CREATE TABLE IF NOT EXISTS ref.portfolio (
    faers_name  TEXT PRIMARY KEY,   -- ex. METFORMIN (nom générique FDA)
    dci_fr      TEXT NOT NULL,      -- ex. METFORMINE (DCI française)
    classe      TEXT
);

-- Normalisation : majuscules, sans accents (LÉVOTHYROXINE -> LEVOTHYROXINE)
CREATE OR REPLACE FUNCTION ref.norm(txt TEXT) RETURNS TEXT
    LANGUAGE sql STABLE AS $$ SELECT upper(unaccent(coalesce(txt, ''))) $$;

-- Pour chaque molécule du portefeuille : les médicaments COMMERCIALISÉS en France qui la contiennent.
-- Correspondance sur mot entier : "IBUPROFENE" ne doit pas capturer "DEXIBUPROFENE".
CREATE OR REPLACE VIEW silver.molecule_cis AS
WITH nb AS (
    -- substances DIFFÉRENTES (un kit 15 mg + 20 mg d'une même molécule n'est pas une association)
    SELECT cis, count(DISTINCT coalesce(nullif(code_substance, ''), ref.norm(denomination_substance)))
                AS nb_substances_actives
    FROM bronze.bdpm_compositions
    WHERE nature_composant = 'SA'
    GROUP BY cis
), sa AS (
    SELECT c.cis,
           c.denomination_substance,
           ref.norm(c.denomination_substance) AS substance_norm,
           nb.nb_substances_actives
    FROM bronze.bdpm_compositions c
    JOIN nb USING (cis)
    WHERE c.nature_composant = 'SA'
)
SELECT DISTINCT ON (p.faers_name, s.cis)
    p.faers_name,
    p.dci_fr,
    p.classe,
    s.cis,
    s.denomination,
    s.titulaires,
    s.type_procedure_amm,
    -- égalité stricte : "décentralisée" contient aussi "centralis"
    coalesce(ref.norm(s.type_procedure_amm) = 'PROCEDURE CENTRALISEE', false) AS procedure_centralisee,
    coalesce(s.surveillance_renforcee = 'Oui', false)   AS surveillance_renforcee,
    sa.denomination_substance,
    (sa.nb_substances_actives > 1)              AS association
FROM ref.portfolio p
JOIN sa
  ON sa.substance_norm ~ ('(^|[^A-Z])' || ref.norm(p.dci_fr) || '([^A-Z]|$)')
JOIN bronze.bdpm_specialites s
  ON s.cis = sa.cis
WHERE ref.norm(s.etat_commercialisation) LIKE 'COMMERCIALIS%'
ORDER BY p.faers_name, s.cis;

-- Vue de contrôle : couverture du portefeuille
CREATE OR REPLACE VIEW ops.portfolio_coverage AS
SELECT p.faers_name,
       p.dci_fr,
       count(m.cis)                                          AS nb_medicaments_fr,
       count(m.cis) FILTER (WHERE m.procedure_centralisee)   AS nb_centralises,
       count(m.cis) FILTER (WHERE m.association)             AS nb_associations
FROM ref.portfolio p
LEFT JOIN silver.molecule_cis m USING (faers_name)
GROUP BY p.faers_name, p.dci_fr
ORDER BY p.faers_name;
