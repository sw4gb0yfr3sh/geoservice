-- Local GIS OSM profile v1. The caller supplies a new, empty --schema per attempt.
-- Keep positive native IDs disambiguated by N/W/R. Each object may serve more
-- than one purpose (e.g. a named church building is also a POI).
-- The operator process supplies validated country-policy languages. Preserve the
-- original name and every localized tag even when no configured language matches.
local languages = {}
for lang in (os.getenv('GEOSERVICE_OSM_LANGUAGES') or ''):gmatch('[^,]+') do
    table.insert(languages, 'name:' .. lang)
end
local function display_name(tags)
    if tags.name then return tags.name end
    for _, key in ipairs(languages) do
        if tags[key] then return tags[key] end
    end
end

local layers = {}
for _, name in ipairs({'admin','places','pois','roads','buildings','water','landcover'}) do
    layers[name] = osm2pgsql.define_table{
        name = name,
        ids = {type='any', id_column='osm_id', type_column='osm_type'},
        columns = {
            {column='class', type='text', not_null=true},
            {column='name', type='text'},
            {column='admin_level', type='text'},
            -- All feature tags, including name:*, ISO codes, refs and surface.
            {column='tags', type='jsonb', not_null=true},
            {column='geom', type='geometry', projection=4326, not_null=true}
        }
    }
end

-- Keep an audit of unassemblable selected geometries. Never substitute a
-- centroid or a line for a broken polygon.
local rejected = osm2pgsql.define_table{
    name='rejected', ids={type='any', id_column='osm_id', type_column='osm_type'},
    columns={{column='layer', type='text'}, {column='admin_level', type='text'}}
}

local function emit(layer, class, tags, geom)
    if not geom or geom:is_null() then
        rejected:insert{layer=layer, admin_level=tags.admin_level}
        return
    end
    layers[layer]:insert{class=class, name=display_name(tags), admin_level=tags.admin_level,
                         tags=tags, geom=geom}
end

local function has_name(tags)
    if tags.name then return true end
    for key in pairs(tags) do
        if key:match('^name:') then return true end
    end
    return false
end

local function named(tags, geom)
    if tags.place then emit('places', tags.place, tags, geom) end
    local kind = tags.amenity or tags.tourism or tags.historic or tags.natural
        or tags.shop or tags.leisure or tags.man_made or tags.waterway
        or tags.aeroway or tags.railway or tags.office or tags.craft
    if kind and has_name(tags) then
        emit('pois', kind, tags, geom)
    end
end

function osm2pgsql.process_node(object)
    local t = object.tags
    if t.place or has_name(t) then
        named(t, object:as_point())
    end
end

local covers = {wood=true, scrub=true, grassland=true, heath=true, wetland=true,
                beach=true, sand=true, bare_rock=true, scree=true}
local function is_water_area(t)
    return t.natural == 'water' or t.water or t.waterway == 'riverbank'
        or t.landuse == 'reservoir' or t.landuse == 'basin'
end

local function area(t, geom)
    -- The point lookup interprets the original level using the selected country policy.
    if t.boundary == 'administrative' and t.admin_level then
        emit('admin', 'administrative', t, geom)
    end
    if t.building and t.building ~= 'no' then emit('buildings', t.building, t, geom) end
    if is_water_area(t) then
        emit('water', t.water or t.waterway or t.landuse or 'water', t, geom)
    elseif t.landuse or covers[t.natural] or t.leisure == 'park' then
        emit('landcover', t.landuse or t.natural or t.leisure, t, geom)
    end
end

function osm2pgsql.process_way(object)
    local t = object.tags
    local line = object:as_linestring()
    -- This is purely cartographic linework. No route graph or node numbering.
    if t.highway and t.area ~= 'yes' then emit('roads', t.highway, t, line) end
    -- Closed water polygons may also carry a linear waterway tag. Emit once.
    if t.natural == 'coastline' then emit('water', 'coastline', t, line) end
    if t.natural ~= 'coastline' and t.waterway and t.area ~= 'yes' and not
        (object.is_closed and t.area ~= 'no' and is_water_area(t)) then
        emit('water', t.waterway, t, line)
    end
    if object.is_closed and t.area ~= 'no' and (t.building or t.landuse or t.leisure
            or t.natural or t.water or t.waterway == 'riverbank' or t.boundary
            or t.amenity or t.place or t.area == 'yes') then
        local polygon = object:as_polygon()
        area(t, polygon)
        named(t, polygon)
    else
        named(t, line)
    end
end

function osm2pgsql.process_relation(object)
    local t = object.tags
    if t.type ~= 'multipolygon' and t.type ~= 'boundary' then return end
    -- A missing whole outer/inner ring can otherwise leave a plausible partial
    -- geometry. Compare available member ways before libosmium stitches rings.
    local ways = 0
    for _, member in ipairs(object.members) do
        if member.type == 'w' then ways = ways + 1 end
    end
    local polygon
    if ways > 0 and #object:as_multilinestring() == ways then
        polygon = object:as_multipolygon()
    end
    area(t, polygon)
    named(t, polygon)
end
