-- Each generation is complete or absent. Flat tiles can legitimately own zero lines.
CREATE TABLE terrain.tile_generations (
    key text PRIMARY KEY, records bigint NOT NULL CHECK (records >= 0)
);
CREATE TABLE terrain.tile_lines (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    key text NOT NULL REFERENCES terrain.tile_generations DEFERRABLE INITIALLY DEFERRED,
    elevation_m integer NOT NULL,
    geom geometry(LineString,3035) NOT NULL CHECK (ST_Length(geom)>0 AND ST_IsValid(geom))
);
CREATE INDEX ON terrain.tile_lines(key);
CREATE INDEX ON terrain.tile_lines USING gist(geom);
CREATE TABLE terrain.revision_tiles (
    revision_id bigint REFERENCES dataset_revisions,
    key text REFERENCES terrain.tile_generations,
    PRIMARY KEY (revision_id,key)
);
