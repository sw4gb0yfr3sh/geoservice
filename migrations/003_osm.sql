-- Stable read interface. Views appear together on the first successful OSM import.
-- Each attempt uses a new private schema, leaving these views available to readers.
CREATE SCHEMA osm;
