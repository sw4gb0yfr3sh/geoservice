-- Only catalog keys change. Immutable revision ids, SQL tables and raster paths survive.
DO $$
BEGIN
    IF NOT pg_try_advisory_xact_lock(71342103,hashtext('europe/portugal/mainland/osm'))
        OR NOT pg_try_advisory_xact_lock(71342103,hashtext('europe/portugal/mainland/terrain'))
        OR NOT pg_try_advisory_xact_lock(71342104::bigint) THEN
        RAISE EXCEPTION 'Finish the existing import, backup, or freshness check before upgrading the catalog.';
    END IF;
END $$;
ALTER TABLE datasets DROP CONSTRAINT datasets_region_id_fkey,
    ADD FOREIGN KEY (region_id) REFERENCES regions ON UPDATE CASCADE;
ALTER TABLE dataset_revisions DROP CONSTRAINT dataset_revisions_region_id_component_fkey,
    ADD FOREIGN KEY (region_id, component) REFERENCES datasets ON UPDATE CASCADE;
UPDATE regions SET region_id='europe/pt/mainland' WHERE region_id='europe/portugal/mainland';
ALTER TABLE regions ADD CHECK (
    region_id ~ '^[a-z]+/[a-z]{2}(/[a-z0-9]+(-[a-z0-9]+)*)?$'
    AND upper(split_part(region_id,'/',2)) = country_code
);

-- A revision has one artifact owner and a membership for every covered area.
-- The cascading published flag makes promotion atomic across all members.
ALTER TABLE dataset_revisions ADD UNIQUE (revision_id,component,published);
CREATE TABLE revision_areas (
    revision_id bigint NOT NULL,
    region_id text NOT NULL,
    component text NOT NULL,
    published boolean NOT NULL,
    PRIMARY KEY (revision_id, region_id),
    FOREIGN KEY (region_id,component) REFERENCES datasets,
    FOREIGN KEY (revision_id,component,published)
        REFERENCES dataset_revisions(revision_id,component,published) ON UPDATE CASCADE
);
CREATE UNIQUE INDEX one_active_area_component ON revision_areas(region_id,component) WHERE published;
CREATE INDEX area_attempts ON revision_areas(region_id,component,revision_id DESC);
INSERT INTO revision_areas SELECT revision_id,region_id,component,published FROM dataset_revisions;
CREATE FUNCTION register_revision_owner() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO revision_areas VALUES (NEW.revision_id, NEW.region_id, NEW.component, NEW.published);
    RETURN NEW;
END $$;
CREATE TRIGGER revision_owner AFTER INSERT ON dataset_revisions
    FOR EACH ROW EXECUTE FUNCTION register_revision_owner();

-- Evaluate on request. Normal point lookups use the indexed individual area masks.
CREATE VIEW revision_coverage AS
    SELECT m.revision_id, ST_UnaryUnion(ST_Collect(r.coverage)) AS coverage
    FROM revision_areas m JOIN regions r USING(region_id)
    GROUP BY m.revision_id;
