-- 001 : tables bronze dans PostgreSQL + suivi des chargements
-- Rejouable : toutes les instructions sont idempotentes.

CREATE SCHEMA IF NOT EXISTS bronze;
CREATE SCHEMA IF NOT EXISTS silver;
CREATE SCHEMA IF NOT EXISTS gold;
CREATE SCHEMA IF NOT EXISTS ops;
CREATE SCHEMA IF NOT EXISTS ref;

-- Déclarations FAERS : on garde le JSON complet (ELT) ; dbt l'aplatira en silver.
-- Une déclaration peut être récupérée pour plusieurs molécules (patient polymédiqué) :
-- la clé est safetyreportid, et on garde la version la plus récente.
CREATE TABLE IF NOT EXISTS bronze.faers_raw (
    safetyreportid       TEXT PRIMARY KEY,
    safetyreportversion  INTEGER,
    receivedate          DATE,
    source_object        TEXT        NOT NULL,
    payload              JSONB       NOT NULL,
    loaded_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS faers_raw_receivedate_idx ON bronze.faers_raw (receivedate);

-- BDPM : copie du dernier snapshot, colonnes texte (typage en silver)
CREATE TABLE IF NOT EXISTS bronze.bdpm_specialites (
    cis                            TEXT PRIMARY KEY,
    denomination                   TEXT,
    forme_pharmaceutique           TEXT,
    voies_administration           TEXT,
    statut_amm                     TEXT,
    type_procedure_amm             TEXT,
    etat_commercialisation         TEXT,
    date_amm                       TEXT,
    statut_bdm                     TEXT,
    numero_autorisation_europeenne TEXT,
    titulaires                     TEXT,
    surveillance_renforcee         TEXT,
    snapshot_date                  DATE NOT NULL
);

CREATE TABLE IF NOT EXISTS bronze.bdpm_compositions (
    cis                    TEXT NOT NULL,
    designation_element    TEXT,
    code_substance         TEXT,
    denomination_substance TEXT,
    dosage                 TEXT,
    reference_dosage       TEXT,
    nature_composant       TEXT,   -- SA = substance active, FT = fraction thérapeutique
    numero_liaison         TEXT,
    snapshot_date          DATE NOT NULL
);
CREATE INDEX IF NOT EXISTS bdpm_compo_cis_idx ON bronze.bdpm_compositions (cis);

-- Objets du data lake déjà chargés (chargement incrémental)
CREATE TABLE IF NOT EXISTS ops.loaded_objects (
    object_key  TEXT PRIMARY KEY,
    records     INTEGER     NOT NULL,
    loaded_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
