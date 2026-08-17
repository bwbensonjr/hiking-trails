# Directions 

- Use Python libraries `geopandas` and `fiona`.

## Scope

This project covers the White Mountain National Forest only, selected with
`ADMIN_ORG LIKE '0922%'` (Forest Service region 09, forest 22). That filter is
deliberate, not a placeholder:

- The WMNF is the only national forest in New Hampshire, so `0922` already
  yields every National Forest System trail in the state. There is nothing to
  add by widening the filter within NH.
- About 37 of the 696 trails cross into western Maine around Evans Notch
  (Stoneham Snomo, Evans Notch Snomo, Caribou, Red Rock, Gilead, Miles Notch,
  Conant and neighbors). These are kept. They belong to the same forest and the
  same guidebook, so the scope is "New Hampshire plus the Maine crossover,"
  not a strict state clip.

The source shapefile is nationwide: 86,073 features across 9 regions and 111
forests, Alaska to Puerto Rico. WMNF is 2.4% of it. `build_site.py --org`
accepts any `ADMIN_ORG` prefix, but the site's single-table layout is sized for
this forest and would need per-forest sharding beyond it.

Trails on non-NFS land in New Hampshire are absent from this source entirely
(Monadnock, Cardigan, Mount Major, Lonesome Lake). Adding them means a second
dataset, not a wider filter.

## Data shape

The published shapefile is linear-referenced. Each row is a `BMP`-to-`EMP`
milepost span of a trail, and a trail (`TRAIL_CN`) gets a new row wherever an
attribute changes. It also carries attribute-only rows with null geometry
(`GIS_MILES == 0`) that duplicate the mapped rows; in WMNF those are 1,095 of
2,093 rows. `trails.py` drops them and stitches the remaining spans into one
line per `TRAIL_CN`.

## Build

- `uv run python trails.py` splits the shapefile into per-trail GeoJSON under
  `output/` and reports file sizes; `--sweep` sizes one typical trail across
  coordinate precisions.
- `uv run python build_site.py` writes the GitHub Pages site to `docs/`
  (`index.html` plus `trails/*.geojson`). `--limit N` builds a small version for
  quick visual checks. GeoJSON output is treated as build-once: it is committed
  and not expected to be regenerated routinely.

`docs/trails-index.json` is a build artifact: simplified lat/lng geometry plus
a bounding box per trail (273 KB, 69 KB gzipped). It exists so rectangle
selection can test and draw 696 trails in the browser without fetching 5.6 MB
of GeoJSON, and it is fetched lazily on first use rather than on page load.

Selection has one set, fed by clicking a trail name, by dragging a rectangle,
or by "Select view". Selected trails draw on the map and are marked in the table rather
than filtered out of it. Clicking a name toggles: it adds the trail at full
resolution, or removes an already-selected one from both the table and the
map. A trail selected by rectangle carries the index's coarse geometry, so
clicking it off and on again is also how it reaches full resolution. A
"Selected only" toggle in the controls bar narrows the table to the selection
and composes with the search, type and district filters; it is disabled when
nothing is selected and releases itself if the selection empties.

"Select view" takes the map's current `getBounds()` through the same
`applyArea` path as a dragged rectangle, so the two compose and either can
follow the other. It draws no rectangle: the box is the frame already on
screen, and one hugging the container edges would only be half visible. It also
leaves the map where it is rather than fitting to what it selected, and it
cancels an armed drag first. This exists because the drag is unreliable on
iOS — pan and pinch to frame the ground, then take it, with no drag gesture
involved. It may end up replacing the rectangle, at least on mobile.

The table header sticks below the controls bar using a `--controls-h` custom
property measured at runtime. Do not hardcode that offset: the bar's height
changes as it wraps, and a fixed value leaves the header hidden behind it.

`style.css`, `app.js` and `trails-index.json` are referenced with a `?v=`
content hash. GitHub Pages serves everything with `max-age=600` and gives no
way to override it, so without this a returning visitor can pair a fresh
`index.html` with a ten-minute-old `app.js` — which showed up once as a
permanently greyed-out "Selected only" button, since `disabled` is in the
static HTML and only the script clears it. Assets must be written before
`render_page` so their hashes can go into the URLs.

`docs/vendor/leaflet/` is Leaflet 1.9.4, committed rather than pulled from a
CDN so the published page has no third-party script dependency. The build does
not create it; it only copies it into alternate `--docs` targets, and prints
the `curl` commands to refetch it if it goes missing. Map tiles still come from
OpenTopoMap and OpenStreetMap at runtime, and the page loads Google Fonts.
