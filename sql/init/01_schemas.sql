-- Architecture médaillon : bronze (brut) -> silver (nettoyé) -> gold (prêt à l'analyse)
-- Le bronze principal est dans MinIO ; ces schémas accueillent les tables chargées puis transformées par dbt.

CREATE SCHEMA IF NOT EXISTS bronze;
CREATE SCHEMA IF NOT EXISTS silver;
CREATE SCHEMA IF NOT EXISTS gold;
CREATE SCHEMA IF NOT EXISTS ops;

-- Journal d'ingestion : traçabilité de chaque exécution (exigence non fonctionnelle)
CREATE TABLE IF NOT EXISTS ops.ingestion_log (
    run_id        UUID PRIMARY KEY,
    source        TEXT        NOT NULL,   -- 'openfda' | 'bdpm' | 'rcp'
    scope         TEXT,                   -- molécule ou fichier concerné
    window_start  DATE,
    window_end    DATE,
    records       INTEGER     NOT NULL DEFAULT 0,
    object_key    TEXT,                   -- chemin de l'objet dans MinIO
    status        TEXT        NOT NULL,   -- 'success' | 'failed'
    error         TEXT,
    started_at    TIMESTAMPTZ NOT NULL,
    finished_at   TIMESTAMPTZ
);
