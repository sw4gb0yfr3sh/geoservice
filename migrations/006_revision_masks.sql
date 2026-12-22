-- Freeze the supported area as published. Country boundaries can change on refresh.
ALTER TABLE revision_areas ADD COLUMN coverage geometry(MultiPolygon,4326);
UPDATE revision_areas m SET coverage=r.coverage FROM regions r WHERE m.region_id=r.region_id;
CREATE FUNCTION snapshot_area_mask() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    SELECT coverage INTO NEW.coverage FROM regions WHERE region_id=NEW.region_id;
    RETURN NEW;
END $$;
CREATE TRIGGER revision_mask BEFORE INSERT ON revision_areas
    FOR EACH ROW EXECUTE FUNCTION snapshot_area_mask();
ALTER TABLE revision_areas ALTER COLUMN coverage SET NOT NULL;
CREATE OR REPLACE VIEW revision_coverage AS
    SELECT revision_id, ST_UnaryUnion(ST_Collect(coverage)) AS coverage
    FROM revision_areas GROUP BY revision_id;
