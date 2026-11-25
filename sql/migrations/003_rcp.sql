-- 003 : documents RCP collectés et leur découpage en rubriques

-- Un document par médicament (CIS). Pour un médicament européen, le texte vient du PDF EMA,
-- partagé par tous les CIS du même produit (ex. OZEMPIC 0,25 mg / 0,5 mg / 1 mg).
CREATE TABLE IF NOT EXISTS bronze.rcp_documents (
    cis          TEXT PRIMARY KEY,
    faers_name   TEXT        NOT NULL,
    source       TEXT        NOT NULL,   -- 'bdpm' | 'ema'
    url          TEXT        NOT NULL,
    object_key   TEXT        NOT NULL,   -- chemin du document brut dans MinIO
    nb_sections  INTEGER     NOT NULL,
    has_4_8      BOOLEAN     NOT NULL,   -- rubrique 4.8 « Effets indésirables » trouvée
    fetched_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS silver.rcp_sections (
    cis           TEXT    NOT NULL REFERENCES bronze.rcp_documents (cis) ON DELETE CASCADE,
    section_code  TEXT    NOT NULL,      -- '4.3', '4.4', '4.8'…
    title         TEXT    NOT NULL,
    content       TEXT    NOT NULL,
    char_count    INTEGER NOT NULL,
    PRIMARY KEY (cis, section_code)
);

-- Contrôle : couverture des RCP par molécule
CREATE OR REPLACE VIEW ops.rcp_coverage AS
SELECT p.faers_name,
       count(d.cis)                          AS nb_rcp,
       count(d.cis) FILTER (WHERE d.has_4_8) AS nb_avec_4_8,
       count(d.cis) FILTER (WHERE d.source = 'ema') AS nb_ema,
       -- L'indicateur utile : au moins un RCP exploitable pour la molécule
       -- (le RCP d'un générique reprend celui du médicament de référence)
       coalesce(bool_or(d.has_4_8), false)   AS molecule_couverte
FROM ref.portfolio p
LEFT JOIN bronze.rcp_documents d USING (faers_name)
GROUP BY p.faers_name
ORDER BY p.faers_name;
