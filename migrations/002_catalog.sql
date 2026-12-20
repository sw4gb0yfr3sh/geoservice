-- Geometry X = longitude, Y = latitude. Use metric projections for distances.
CREATE TABLE regions (
    region_id text PRIMARY KEY CHECK (region_id ~ '^[a-z0-9-]+(/[a-z0-9-]+)*$'),
    name text NOT NULL CHECK (btrim(name) <> ''),
    country_code text NOT NULL CHECK (country_code ~ '^[A-Z]{2}$'),
    coverage geometry(MultiPolygon, 4326) NOT NULL,
    provenance jsonb NOT NULL CHECK (jsonb_typeof(provenance) = 'object'),
    CHECK (NOT ST_IsEmpty(coverage) AND ST_IsValid(coverage)),
    CHECK (ST_CoveredBy(coverage, ST_MakeEnvelope(-180, -90, 180, 90, 4326)))
);
CREATE INDEX regions_coverage_gist ON regions USING gist (coverage);

CREATE TABLE datasets (
    region_id text REFERENCES regions,
    component text CHECK (component IN ('osm', 'dem', 'contours', 'hillshade')),
    freshness text NOT NULL DEFAULT 'not_checked'
        CHECK (freshness IN ('not_checked', 'unknown', 'current', 'newer_available')),
    checked_at timestamptz,
    PRIMARY KEY (region_id, component),
    CHECK ((freshness = 'not_checked') = (checked_at IS NULL))
);

-- One immutable identity per attempt. Keep successful, superseded and failed history.
CREATE TABLE dataset_revisions (
    revision_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    region_id text NOT NULL,
    component text NOT NULL,
    FOREIGN KEY (region_id, component) REFERENCES datasets,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    state text NOT NULL DEFAULT 'importing' CHECK (state IN ('importing','ready','failed')),
    error text CHECK (length(btrim(error)) BETWEEN 1 AND 500),
    published boolean NOT NULL DEFAULT false,
    -- Source and layer objects are validated by the catalog before publication.
    source jsonb NOT NULL CHECK (jsonb_typeof(source) = 'object'),
    layers jsonb CHECK (jsonb_typeof(layers) = 'array' AND jsonb_array_length(layers) > 0),
    CHECK ((state = 'importing') = (finished_at IS NULL)),
    CHECK (finished_at >= started_at),
    CHECK ((state = 'failed') = (error IS NOT NULL)),
    CHECK ((state = 'ready') = (layers IS NOT NULL)),
    CHECK (NOT published OR state = 'ready')
);
CREATE UNIQUE INDEX one_published ON dataset_revisions(region_id, component) WHERE published;
CREATE UNIQUE INDEX one_staging ON dataset_revisions(region_id, component) WHERE state = 'importing';
CREATE INDEX import_history ON dataset_revisions(region_id, component, revision_id DESC);
