-- 005 : comptages openFDA (détection des signaux) et résultats de l'IA

-- Comptages agrégés fournis par l'API openFDA (paramètre `count`), sur la période du portefeuille.
--   scope = 'ALL'           : toute la base FAERS (le « bruit de fond » de comparaison)
--   scope = <molécule>      : déclarations où la molécule est citée avec un médicament suspect
--   reaction_pt = '__total__' : nombre total de déclarations du périmètre
CREATE TABLE IF NOT EXISTS bronze.openfda_counts (
    scope        TEXT        NOT NULL,
    reaction_pt  TEXT        NOT NULL,
    n            BIGINT      NOT NULL,
    period_start DATE        NOT NULL,
    period_end   DATE        NOT NULL,
    fetched_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (scope, reaction_pt)
);

CREATE SCHEMA IF NOT EXISTS ia;

-- Qualification de chaque signal par comparaison sémantique avec le RCP (BGE-M3 + Qdrant)
CREATE TABLE IF NOT EXISTS ia.signal_rcp_check (
    faers_name     TEXT        NOT NULL,
    reaction_pt    TEXT        NOT NULL,
    statut         TEXT        NOT NULL,   -- 'connu' | 'a_verifier' | 'non_retrouve'
    similarite     REAL        NOT NULL,   -- cosinus entre l'effet et la meilleure ligne du RCP
    section_code   TEXT,
    passage        TEXT,                   -- la ligne du RCP la plus proche (preuve pour l'expert)
    cis            TEXT,
    modele         TEXT        NOT NULL,   -- modèle d'embeddings utilisé
    checked_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (faers_name, reaction_pt)
);
