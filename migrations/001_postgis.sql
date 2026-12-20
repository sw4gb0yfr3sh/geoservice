-- The image normally enables PostGIS during first initialization.
-- Also support an existing database with the extension available but disabled.
CREATE EXTENSION IF NOT EXISTS postgis;
