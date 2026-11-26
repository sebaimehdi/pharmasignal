-- 004 : empreinte (ETag) des objets chargés
-- Un fichier du data lake peut être réécrit (mois en cours rafraîchi chaque jour) :
-- on le recharge dès que son empreinte change.

ALTER TABLE ops.loaded_objects ADD COLUMN IF NOT EXISTS etag TEXT;
