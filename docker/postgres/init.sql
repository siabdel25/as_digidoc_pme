-- =============================================================================
-- Initialisation PostgreSQL (exécuté UNE SEULE fois, à la création du volume).
--
-- Les tables sont créées par `manage.py migrate` ; ce script ne configure que
-- des réglages serveur utiles au projet :
--   * extension pg_trgm : accélère les recherches ILIKE (numéro, fournisseur) ;
--   * timezone / formats par défaut ;
--   * statistiques d'échantillonnage plus précises sur les colonnes JSONB.
-- =============================================================================

-- Recherche "contains" efficace sur number / supplier_name
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- Accent-insensitive (utile si l'on passe un jour à des colonnes CITEXT)
CREATE EXTENSION IF NOT EXISTS unaccent;

-- La base par défaut de l'image postgres est ${POSTGRES_DB} : on applique les
-- réglages à cette base et au rôle applicatif.
ALTER DATABASE :"DBNAME" SET timezone TO 'UTC';
ALTER DATABASE :"DBNAME" SET statement_timeout TO '60s';

ALTER ROLE :"DBUSER" SET statement_timeout TO '60s';
ALTER ROLE :"DBUSER" SET idle_in_transaction_session_timeout TO '120s';
ALTER ROLE :"DBUSER" SET lock_timeout TO '10s';
