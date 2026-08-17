"""Build the GitHub Pages site: one GeoJSON per trail plus a browsable index.

Writes docs/index.html and docs/trails/*.geojson. Point GitHub Pages at the
docs/ folder on main to publish.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import shutil
from datetime import date
from pathlib import Path

import trails as T

DOCS = Path("docs")

# Leaflet is vendored rather than pulled from a CDN, so the published page has
# no third-party script dependency. Committed to the repo; the build only
# copies it into alternate --docs targets.
VENDOR = Path("vendor/leaflet")
VENDOR_ENTRY = VENDOR / "leaflet.js"
LEAFLET_URL = "https://unpkg.com/leaflet@1.9.4/dist"

# Aggressive for a thumbnail overview: about 90 m of positional slack.
HERO_SIMPLIFY = 0.001
HERO_WIDTH = 720

# Geometry index behind rectangle selection. Finer than the hero because it
# decides membership, not appearance: about 25 m of slack, coordinates rounded
# to 4 decimals (roughly 11 m).
INDEX_SIMPLIFY = 0.00025
INDEX_DECIMALS = 4
INDEX_FILE = "trails-index.json"

# The NH/ME line runs near this longitude through Evans Notch. Approximate, and
# only used to count the crossover trails for the footer note; it is not a
# state clip and nothing is filtered by it.
ME_LONGITUDE = -70.98

# Column set for the index table. (key, header, css class, numeric?)
COLUMNS = [
    ("name", "Trail", "col-name", False),
    ("no", "No.", "col-no", False),
    ("miles", "Miles", "col-miles", True),
    ("type", "Type", "col-type", False),
    ("klass", "Class", "col-class", True),
    ("surface", "Surface", "col-surface", False),
    ("grade", "Grade", "col-grade", False),
    ("district", "District", "col-district", False),
    ("size", "GeoJSON", "col-size", True),
]


def hero_svg(trails):
    """Draw every trail as one polyline, USGS-thumbnail style.

    Returns (markup, vertex_count). Longitude is scaled by cos(lat) so the
    network keeps its true proportions instead of squashing toward the pole.
    """
    minx, miny, maxx, maxy = trails.total_bounds
    kx = math.cos(math.radians((miny + maxy) / 2))
    span_x = (maxx - minx) * kx
    span_y = maxy - miny
    scale = HERO_WIDTH / span_x
    height = round(span_y * scale)

    def project(x, y):
        return ((x - minx) * kx * scale, (maxy - y) * scale)

    paths, n_vert = [], 0
    for _, row in trails.iterrows():
        geom = row.geometry.simplify(HERO_SIMPLIFY, preserve_topology=False)
        parts = geom.geoms if geom.geom_type == "MultiLineString" else [geom]
        d = []
        for part in parts:
            pts = [project(x, y) for x, y in part.coords]
            if len(pts) < 2:
                continue
            n_vert += len(pts)
            d.append("M" + " ".join(f"{px:.0f} {py:.0f}" for px, py in pts))
        if d:
            paths.append(
                f'<path id="t{html.escape(str(row["TRAIL_CN"]))}" d="{"".join(d)}"/>'
            )
    markup = (
        f'<svg class="hero-map" viewBox="0 0 {HERO_WIDTH} {height}" '
        f'role="img" aria-label="All {len(trails)} mapped trails in the White '
        f'Mountain National Forest" fill="none">{"".join(paths)}</svg>'
    )
    return markup, n_vert


def trails_index(trails):
    """Simplified lat/lng geometry per trail, for client-side area selection.

    Each entry is {cn, b: [south, west, north, east], p: [[[lat, lng], ...]]}.
    The bounding box is a cheap reject; the points settle whether a trail
    actually crosses the selected rectangle rather than merely straddling it.
    """
    wgs84 = trails.to_crs(T.GEOJSON_CRS)
    d = INDEX_DECIMALS
    items, n_pts = [], 0
    for i in range(len(wgs84)):
        row = wgs84.iloc[i]
        geom = row.geometry.simplify(INDEX_SIMPLIFY, preserve_topology=False)
        parts = geom.geoms if geom.geom_type == "MultiLineString" else [geom]
        strands = []
        for part in parts:
            pts = [[round(y, d), round(x, d)] for x, y in part.coords]
            if len(pts) >= 2:
                strands.append(pts)
                n_pts += len(pts)
        if not strands:
            continue
        west, south, east, north = row.geometry.bounds
        items.append({
            "cn": str(row["TRAIL_CN"]),
            "b": [round(south, d), round(west, d), round(north, d), round(east, d)],
            "p": strands,
        })
    return items, n_pts


def _text(value):
    if value is None or value != value or value == "":
        return "—"
    return html.escape(str(value))


def table_html(rows):
    head = "".join(
        f'<th scope="col" class="{cls}" aria-sort="none">'
        f'<button type="button" data-key="{key}"'
        f'{" data-numeric" if num else ""}>{label}'
        f'<span class="arrow" aria-hidden="true"></span></button></th>'
        for key, label, cls, num in COLUMNS
    )
    body = []
    for r in rows:
        gaps = (
            f'<span class="gaps" title="Published linework has '
            f'{r["parts"]} disconnected pieces">gaps</span>'
            if r["parts"] > 1
            else ""
        )
        body.append(
            f'<tr data-cn="{html.escape(r["cn"])}" '
            f'data-search="{html.escape((r["name"] + " " + str(r["no"])).lower())}" '
            f'data-type="{html.escape(r["type"])}" '
            f'data-district="{html.escape(r["district"])}">'
            f'<td class="col-name"><a href="trails/{html.escape(r["file"])}">'
            f'{_text(r["name"])}</a>{gaps}</td>'
            f'<td class="col-no">{_text(r["no"])}</td>'
            f'<td class="col-miles" data-miles="{r["miles"]:.4f}">'
            f'<span class="mi">{r["miles"]:.2f}</span>'
            f'<span class="len" style="width:{r["bar"]:.1f}%"></span></td>'
            f'<td class="col-type">{_text(r["type"].title())}</td>'
            f'<td class="col-class" data-klass="{r["klass"] or 0}">'
            f'{_text(r["klass"] or None)}</td>'
            f'<td class="col-surface">{_text(r["surface"])}</td>'
            f'<td class="col-grade">{_text(r["grade"])}</td>'
            f'<td class="col-district">{_text(r["district"])}</td>'
            # The name link previews on the map once JS loads, so the size cell
            # is the durable way to actually fetch the file.
            f'<td class="col-size" data-size="{r["size"]}">'
            f'<a href="trails/{html.escape(r["file"])}" download '
            f'title="Download {html.escape(r["file"])}">'
            f'{r["size"] / 1024:.1f}<span class="unit">KB</span></a></td>'
            f"</tr>"
        )
    return (
        f'<div class="table-wrap"><table id="trails"><thead><tr>{head}</tr></thead>'
        f'<tbody>{"".join(body)}</tbody></table></div>'
    )


def collect_rows(trails, sizes):
    longest = max(float(t) for t in trails["SEGMENT_LE"]) or 1.0
    rows = []
    for i in range(len(trails)):
        t = trails.iloc[i]
        miles = float(t["SEGMENT_LE"])
        rows.append({
            "cn": str(t["TRAIL_CN"]),
            "name": str(t["TRAIL_NAME"]),
            "no": t["TRAIL_NO"],
            "miles": miles,
            "bar": 100.0 * miles / longest,
            "type": str(t["TRAIL_TYPE"] or ""),
            "klass": t["TRAIL_CLAS"],
            "surface": t["TRAIL_SURF"],
            "grade": t["TYPICAL_TR"],
            "district": str(t["MANAGING_O"] or ""),
            "parts": T.n_parts(t.geometry),
            "file": T.trail_filename(t),
            "size": sizes[i][1],
        })
    return rows


def options(rows, key):
    return "".join(
        f'<option value="{html.escape(v)}">{html.escape(v.title())}</option>'
        for v in sorted({r[key] for r in rows if r[key]})
    )


def content_tag(path):
    """Short content hash, used to version asset URLs.

    GitHub Pages serves everything with max-age=600 and no way to override it,
    so a returning visitor can pair a fresh index.html with a ten-minute-old
    app.js. Naming assets by content makes that mismatch a cache miss.
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()[:10]


def ensure_vendor(docs):
    """Make sure the target docs tree carries its own copy of Leaflet."""
    if (docs / VENDOR_ENTRY).exists():
        return True
    if (DOCS / VENDOR).is_dir():
        shutil.copytree(DOCS / VENDOR, docs / VENDOR, dirs_exist_ok=True)
        print(f"copied vendored Leaflet into {docs / VENDOR}")
        return True
    print(f"WARNING: {docs / VENDOR_ENTRY} is missing, so the preview map will "
          f"not load.\n  Fetch it with:\n"
          f"    mkdir -p {docs / VENDOR}/images\n"
          f"    curl -fsSL {LEAFLET_URL}/leaflet.js -o {docs / VENDOR}/leaflet.js\n"
          f"    curl -fsSL {LEAFLET_URL}/leaflet.css -o {docs / VENDOR}/leaflet.css\n"
          f"    for f in layers.png layers-2x.png marker-icon.png "
          f"marker-icon-2x.png marker-shadow.png; do \\\n"
          f"      curl -fsSL {LEAFLET_URL}/images/$f -o {docs / VENDOR}/images/$f; done")
    return False


def count_maine(trails):
    """Trails reaching east of the state line, for the scope note. Approximate."""
    return int((trails.geometry.bounds["maxx"] > ME_LONGITUDE).sum())


def render_page(trails, rows, hero, hero_verts, assets):
    css = "style.css?v=" + assets["style.css"]
    js = "app.js?v=" + assets["app.js"]
    index_url = INDEX_FILE + "?v=" + assets[INDEX_FILE]
    n_maine = count_maine(trails)
    # Lets the map open on the whole forest without fetching any geometry.
    west, south, east, north = trails.to_crs(T.GEOJSON_CRS).total_bounds
    extent = f"{south:.6f},{west:.6f},{north:.6f},{east:.6f}"
    total_mi = sum(r["miles"] for r in rows)
    total_kb = sum(r["size"] for r in rows) / 1024
    multi = sum(1 for r in rows if r["parts"] > 1)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>New Hampshire and Maine National Forest Trails</title>
<meta name="description" content="All {len(rows)} National Forest System trails in
New Hampshire and Maine, the whole White Mountain National Forest, each as a
downloadable GeoJSON line.">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Archivo+Narrow:wght@500;700&amp;family=IBM+Plex+Mono:wght@400;500&amp;family=IBM+Plex+Sans:wght@400;500&amp;display=swap" rel="stylesheet">
<link rel="stylesheet" href="vendor/leaflet/leaflet.css">
<link rel="stylesheet" href="{css}">
</head>
<body>
<header class="masthead">
  <div class="masthead-text">
    <p class="eyebrow">USDA Forest Service &middot; White Mountain National Forest</p>
    <h1>New Hampshire and Maine<br>National Forest Trails</h1>
    <p class="lede">Every National Forest trail in New Hampshire and Maine as a
    downloadable GeoJSON file.</p>
    <dl class="facts">
      <div><dt>Trails</dt><dd>{len(rows)}</dd></div>
      <div><dt>Miles</dt><dd>{total_mi:,.0f}</dd></div>
      <div><dt>Vertices</dt><dd>{sum(T.n_vertices(g) for g in trails.geometry):,}</dd></div>
      <div><dt>GeoJSON</dt><dd>{total_kb / 1024:.1f} MB</dd></div>
    </dl>
  </div>
  <figure class="masthead-map">
    {hero}
    <figcaption>All {len(rows)} trails, simplified to {hero_verts:,} vertices.
    <span class="hint">Hover a row to find it here.</span>
    Click a trail name to add it to the map, and again to remove it.</figcaption>
  </figure>
</header>

<main>
  <section id="map-panel" class="map-panel" hidden aria-labelledby="map-title">
    <div class="map-head">
      <h2 id="map-title" tabindex="-1">Preview</h2>
      <div class="map-counts">
        <p class="map-count"><span id="map-n">0</span> selected</p>
        <p class="map-area" id="map-area" hidden></p>
      </div>
      <button type="button" id="map-view"
              title="Select every trail in the map's current view">Select view</button>
      <button type="button" id="map-select" aria-pressed="false">Select area</button>
      <button type="button" id="map-clear">Clear</button>
      <button type="button" id="map-close">Close</button>
    </div>
    <div id="map" data-extent="{extent}" data-index="{index_url}"></div>
  </section>

  <div class="controls">
    <div class="field field-search">
      <label for="q">Search trails</label>
      <input type="search" id="q" placeholder="Name or trail number"
             autocomplete="off" spellcheck="false">
    </div>
    <div class="field">
      <label for="type">Type</label>
      <select id="type"><option value="">All</option>{options(rows, "type")}</select>
    </div>
    <div class="field">
      <label for="district">District</label>
      <select id="district"><option value="">All</option>{options(rows, "district")}</select>
    </div>
    <button type="button" id="only-selected" class="bar-button"
            aria-pressed="false" disabled>Selected only</button>
    <button type="button" id="map-toggle" class="bar-button"
            aria-expanded="false" aria-controls="map-panel">Show map</button>
    <p class="tally" role="status" aria-live="polite">
      <span id="shown">{len(rows)}</span> of {len(rows)} trails</p>
  </div>

  {table_html(rows)}
  <p class="empty" hidden>No trail matches that search.</p>
</main>

<footer>
  <p><strong>Source.</strong> <a
  href="https://data.fs.usda.gov/geodata/edw/datasets.php">USDA Forest Service
  EDW</a>, <code>Trans_Trail_NFS_Publish</code>, published 2026-06-28. Built
  {date.today():%Y-%m-%d} from <code>ADMIN_ORG LIKE '0922%'</code>.</p>
  <p><strong>Scope.</strong> The White Mountain is the only national forest in
  New Hampshire, so this is every National Forest System trail in the state,
  plus roughly {n_maine} that cross into western Maine around Evans Notch.
  Those are kept, not clipped out. Trails on
  non-forest land are not in this source: Monadnock, Cardigan, Mount Major and
  Lonesome Lake are all absent.</p>
  <p><strong>Miles</strong> is the summed <code>SEGMENT_LENGTH</code> of a trail's
  spans, the Forest Service's own measure, not the GIS length.
  <strong>District</strong> is the raw <code>MANAGING_ORG</code> code; the source
  metadata does not publish district names.
  <strong>Gaps</strong> marks the {multi} trails whose published linework is in
  disconnected pieces, so they arrive as a MultiLineString.</p>
  <p>Coordinates are WGS84 at 6 decimal places, about 11&nbsp;cm. Trails with no
  linework in the source are absent.</p>
</footer>
<script src="vendor/leaflet/leaflet.js"></script>
<script src="{js}"></script>
</body>
</html>
"""


STYLE = """/* USGS quadrangle: woodland tint, contour sienna, trail symbology. */
:root {
  --woodland: #e7eedd;
  --woodland-deep: #d7e3c6;
  --sheet: #fcfcf8;
  --contour: #9c5f28;
  --spruce: #1e3a2c;
  --water: #47788f;
  --ink: #2b312a;
  --muted: #6a7364;
  --rule: #c2cfb1;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--woodland);
  color: var(--ink);
  font: 400 16px/1.55 "IBM Plex Sans", system-ui, sans-serif;
  -webkit-text-size-adjust: 100%;
}
a { color: var(--contour); text-decoration-thickness: 1px; text-underline-offset: 2px; }
a:hover { color: var(--spruce); }
:focus-visible { outline: 2px solid var(--contour); outline-offset: 2px; }

/* --- masthead ------------------------------------------------------------ */
.masthead {
  display: grid;
  grid-template-columns: minmax(0, 1.12fr) minmax(0, 0.84fr);
  gap: clamp(1.5rem, 4vw, 3.5rem);
  align-items: start;
  max-width: 1180px;
  margin: 0 auto;
  padding: clamp(1.75rem, 5vw, 3.5rem) clamp(1rem, 4vw, 2.5rem) 1.5rem;
}
.eyebrow {
  margin: 0 0 1rem;
  font: 500 0.7rem/1 "IBM Plex Mono", monospace;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--muted);
}
h1 {
  margin: 0;
  /* Sized so "NEW HAMPSHIRE AND MAINE" holds one line at every width; the
     lower bound is what keeps "MAINE" from orphaning on a 375px screen. */
  font: 700 clamp(1.65rem, 4vw, 3.05rem)/1.0 "Archivo Narrow", sans-serif;
  letter-spacing: -0.01em;
  text-transform: uppercase;
  color: var(--spruce);
}
/* No max-width: the lede should run to the same measure as the title above it,
   which the masthead column already sets. */
.lede { margin: 1rem 0 0; color: var(--muted); }
.facts {
  display: flex;
  flex-wrap: wrap;
  gap: 0 clamp(1.25rem, 4vw, 2.5rem);
  margin: 1.75rem 0 0;
  padding-top: 1.25rem;
  border-top: 1px solid var(--rule);
}
.facts dt {
  font: 500 0.68rem/1 "IBM Plex Mono", monospace;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--muted);
}
.facts dd {
  margin: 0.3rem 0 0;
  font: 500 1.5rem/1 "Archivo Narrow", sans-serif;
  color: var(--spruce);
  font-variant-numeric: tabular-nums;
}

/* The hero is the data: every trail line in the forest. */
.masthead-map { margin: 0; }
.hero-map {
  display: block;
  width: 100%;
  height: auto;
  max-height: 70vh;
  overflow: visible;
}
.hero-map path {
  stroke: var(--spruce);
  stroke-width: 1.1;
  stroke-opacity: 0.55;
  stroke-linecap: round;
  transition: stroke 120ms, stroke-width 120ms, stroke-opacity 120ms;
}
.hero-map path.on {
  stroke: var(--contour);
  stroke-width: 3;
  stroke-opacity: 1;
}
.masthead-map figcaption {
  margin-top: 0.85rem;
  font: 400 0.72rem/1.45 "IBM Plex Mono", monospace;
  color: var(--muted);
}

/* --- preview map ---------------------------------------------------------- */
.map-panel {
  margin: 1.5rem 0 0;
  border: 1px solid var(--rule);
  border-top: 2px solid var(--spruce);
  background: var(--sheet);
}
.map-panel[hidden] { display: none; }
.map-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem 0.75rem;
  padding: 0.7rem 0.85rem;
  border-bottom: 1px solid var(--rule);
}
.map-head h2 {
  margin: 0;
  font: 700 0.8rem/1 "Archivo Narrow", sans-serif;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--spruce);
}
.map-head h2:focus-visible { outline: 2px solid var(--contour); outline-offset: 3px; }
.map-count, .map-area {
  margin: 0;
  font: 400 0.75rem/1 "IBM Plex Mono", monospace;
  color: var(--muted);
}
.map-counts {
  display: flex;
  flex-wrap: wrap;
  gap: 0.3rem 0.75rem;
  margin-right: auto;
}
.map-area { color: var(--contour); }
.map-area[hidden] { display: none; }
#map-select[aria-pressed="true"] {
  color: var(--sheet);
  background: var(--contour);
  border-color: var(--contour);
}
/* Crosshair while arming, so the map reads as a drawing surface. touch-action
   keeps a finger drag from scrolling the page instead of drawing a box. */
.map-panel.selecting #map { cursor: crosshair; touch-action: none; }
.map-panel.selecting .leaflet-grab { cursor: crosshair; }
.map-head button {
  font: 500 0.7rem/1 "IBM Plex Mono", monospace;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--spruce);
  background: none;
  border: 1px solid var(--rule);
  border-radius: 2px;
  padding: 0.4rem 0.6rem;
  min-height: 2rem;
  cursor: pointer;
}
.map-head button:hover { border-color: var(--contour); color: var(--contour); }
.map-head button[disabled] {
  color: var(--muted);
  border-color: var(--rule);
  cursor: default;
}
#map {
  height: clamp(320px, 55vh, 560px);
  background: var(--woodland-deep);
}
/* Leaflet ships its own type; keep it in the page's voice. */
.leaflet-container { font-family: "IBM Plex Sans", system-ui, sans-serif; }
.leaflet-popup-content { margin: 0.7rem 0.85rem; }
.popup-name {
  display: block;
  font: 700 0.95rem/1.2 "Archivo Narrow", sans-serif;
  text-transform: uppercase;
  color: var(--spruce);
}
.popup-meta {
  display: block;
  margin-top: 0.25rem;
  font: 400 0.75rem/1.4 "IBM Plex Mono", monospace;
  color: var(--muted);
}
/* Ties a table row to its colour on the map. */
.swatch {
  display: inline-block;
  width: 0.6rem;
  height: 0.6rem;
  margin-right: 0.4em;
  border-radius: 50%;
  vertical-align: baseline;
}

/* --- controls ------------------------------------------------------------ */
main {
  max-width: 1180px;
  margin: 0 auto;
  padding: 0 clamp(1rem, 4vw, 2.5rem) 3rem;
}
.controls {
  display: flex;
  flex-wrap: wrap;
  align-items: end;
  gap: 1rem;
  padding: 1.15rem 0;
  border-top: 2px solid var(--spruce);
  border-bottom: 1px solid var(--rule);
  position: sticky;
  top: 0;
  background: var(--woodland);
  z-index: 2;
}
.field { display: flex; flex-direction: column; gap: 0.35rem; }
.field-search { flex: 1 1 15rem; }
.field label {
  font: 500 0.68rem/1 "IBM Plex Mono", monospace;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--muted);
}
input[type="search"], select {
  font: 400 0.95rem/1 "IBM Plex Sans", sans-serif;
  color: var(--ink);
  background: var(--sheet);
  border: 1px solid var(--rule);
  border-radius: 2px;
  padding: 0.55rem 0.6rem;
  min-height: 2.5rem;
}
input[type="search"] { width: 100%; }
.bar-button {
  align-self: end;
  min-height: 2.5rem;
  padding: 0.55rem 0.8rem;
  font: 500 0.7rem/1 "IBM Plex Mono", monospace;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--spruce);
  background: var(--sheet);
  border: 1px solid var(--rule);
  border-radius: 2px;
  cursor: pointer;
  white-space: nowrap;
}
.bar-button:hover:not(:disabled) { border-color: var(--contour); color: var(--contour); }
.bar-button[aria-expanded="true"] { border-color: var(--spruce); }
.bar-button[aria-pressed="true"] {
  color: var(--sheet);
  background: var(--contour);
  border-color: var(--contour);
}
.bar-button:disabled { opacity: 0.45; cursor: default; }
.tally {
  margin: 0 0 0 auto;
  font: 500 0.78rem/1 "IBM Plex Mono", monospace;
  color: var(--muted);
  white-space: nowrap;
}
#shown { color: var(--spruce); }

/* --- table --------------------------------------------------------------- */
table { width: 100%; border-collapse: collapse; }
thead th {
  position: sticky;
  /* Measured from the controls bar at runtime; a hardcoded offset goes stale
     the moment that bar wraps to another line. */
  top: var(--controls-h, 6rem);
  background: var(--woodland);
  padding: 0;
  text-align: left;
  border-bottom: 1px solid var(--rule);
  z-index: 1;
}
thead button {
  display: flex;
  align-items: center;
  gap: 0.3rem;
  width: 100%;
  padding: 0.7rem 0.5rem;
  font: 500 0.68rem/1.2 "IBM Plex Mono", monospace;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  color: var(--muted);
  background: none;
  border: 0;
  cursor: pointer;
  text-align: inherit;
}
thead button:hover { color: var(--spruce); }
.arrow::after { content: ""; }
[aria-sort="ascending"] .arrow::after { content: "\\2191"; }
[aria-sort="descending"] .arrow::after { content: "\\2193"; }
[aria-sort]:not([aria-sort="none"]) button { color: var(--spruce); }

tbody tr { border-bottom: 1px solid #dde6d1; }
tbody tr:nth-child(even) { background: #eff4e8; }
tbody tr:hover, tbody tr:focus-within { background: var(--woodland-deep); }
/* Selected rows are marked, not filtered, so they stay findable in place. */
tbody tr.selected { background: #e6ecdb; box-shadow: inset 3px 0 0 var(--contour); }
tbody tr.selected:hover { background: var(--woodland-deep); }
td { padding: 0.5rem; vertical-align: baseline; }
.col-name a { font-weight: 500; }
.col-no, .col-class, .col-size { font-family: "IBM Plex Mono", monospace; font-size: 0.85rem; }
.col-class, .col-size, .col-miles { text-align: right; }
/* Numeric headers align with their digits. */
.col-class button, .col-size button, .col-miles button { justify-content: flex-end; }

/* Width hints so Surface stops crowding out Grade and District. */
.col-name { width: 25%; }
.col-no { width: 8%; }
.col-miles { width: 12%; min-width: 7rem; }
.col-type { width: 7%; }
.col-class { width: 6%; }
.col-surface { width: 17%; }
.col-grade { width: 9%; white-space: nowrap; }
.col-district { width: 9%; }
.col-size { width: 7%; white-space: nowrap; }
.mi {
  display: block;
  font: 500 0.9rem/1.2 "IBM Plex Mono", monospace;
  font-variant-numeric: tabular-nums;
  color: var(--spruce);
}
/* Length as topo trail symbology: dashed for foot, dash-dot for snow. */
.len { display: block; height: 2px; margin-top: 0.2rem; margin-left: auto; min-width: 3px; }
[data-type="TERRA"] .len {
  background: repeating-linear-gradient(90deg, var(--spruce) 0 6px, transparent 6px 10px);
}
[data-type="SNOW"] .len {
  background: repeating-linear-gradient(90deg, var(--water) 0 7px, transparent 7px 10px,
              var(--water) 10px 12px, transparent 12px 15px);
}
.col-type, .col-surface, .col-grade, .col-district { color: var(--muted); font-size: 0.88rem; }
.col-district { font-family: "IBM Plex Mono", monospace; font-size: 0.8rem; }
.unit { color: var(--muted); font-size: 0.72rem; margin-left: 0.15em; }
.gaps {
  margin-left: 0.5em;
  padding: 0.1em 0.35em;
  font: 500 0.62rem/1.4 "IBM Plex Mono", monospace;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--contour);
  border: 1px solid currentColor;
  border-radius: 2px;
  white-space: nowrap;
}
.empty { padding: 2.5rem 0.5rem; color: var(--muted); text-align: center; }

footer {
  max-width: 1180px;
  margin: 0 auto;
  padding: 2rem clamp(1rem, 4vw, 2.5rem) 4rem;
  border-top: 1px solid var(--rule);
  font-size: 0.84rem;
  color: var(--muted);
}
footer p { max-width: 78ch; }
footer strong { color: var(--spruce); font-weight: 500; }
code { font: 400 0.92em "IBM Plex Mono", monospace; }

@media (max-width: 900px) {
  /* Title first on narrow screens; the map is atmosphere, not the lead. */
  .masthead { grid-template-columns: 1fr; }
  .hero-map { max-height: 34vh; margin-inline: auto; width: auto; max-width: 100%; }
  .masthead-map { margin-top: 0.5rem; }
}
@media (hover: none) {
  .hint { display: none; }
}
@media (max-width: 780px) {
  /* All nine columns stop fitting here, not at 700 -- below that the page
     itself scrolls sideways. */
  .col-surface, .col-grade, .col-district, .col-class { display: none; }
  .tally { margin-left: 0; }
  /* Sticky needs the viewport as its scroll container, so drop it before the
     table gets an overflow wrapper. */
  .controls { position: static; }
  thead th { position: static; }
  .table-wrap { overflow-x: auto; }
  td, thead button { padding: 0.45rem 0.35rem; }
  .col-name { width: auto; }
  .col-miles { min-width: 4.25rem; }
}
@media (max-width: 560px) {
  .col-no { display: none; }
}
@media (max-width: 360px) {
  /* Below this the title's first line orphans "MAINE" onto its own row. */
  h1 { font-size: 1.45rem; }
}
@media (prefers-reduced-motion: reduce) {
  .hero-map path { transition: none; }
}
"""


APP_JS = """// Progressive enhancement: the table is already complete in the HTML.
const table = document.getElementById("trails");
const tbody = table.tBodies[0];
const rows = [...tbody.rows];
const q = document.getElementById("q");
const typeSel = document.getElementById("type");
const districtSel = document.getElementById("district");
const shown = document.getElementById("shown");
const empty = document.querySelector(".empty");

const rowByCn = new Map(rows.map((r) => [r.dataset.cn, r]));
const onlyBtn = document.getElementById("only-selected");
let onlySelected = false;

function apply() {
  const term = q.value.trim().toLowerCase();
  const type = typeSel.value;
  const district = districtSel.value;
  let n = 0;
  for (const row of rows) {
    const hit =
      (!term || row.dataset.search.includes(term)) &&
      (!type || row.dataset.type === type) &&
      (!district || row.dataset.district === district) &&
      (!onlySelected || row.classList.contains("selected"));
    row.hidden = !hit;
    if (hit) n++;
  }
  shown.textContent = n;
  empty.hidden = n > 0;
}

// Called once per user action rather than per trail, so a rectangle selecting
// hundreds re-filters the table once instead of hundreds of times.
function syncSelectionUi() {
  onlyBtn.disabled = drawn.size === 0;
  // Leaving the filter on with nothing selected would strand an empty table.
  if (onlySelected && drawn.size === 0) {
    onlySelected = false;
    onlyBtn.setAttribute("aria-pressed", "false");
  }
  apply();
}

onlyBtn.addEventListener("click", () => {
  onlySelected = !onlySelected;
  onlyBtn.setAttribute("aria-pressed", onlySelected ? "true" : "false");
  apply();
});

const keyFor = {
  // The link text only, so the "gaps" badge stays out of the sort key.
  name: (r) => r.cells[0].querySelector("a").textContent.trim().toLowerCase(),
  no: (r) => r.cells[1].textContent.trim(),
  miles: (r) => parseFloat(r.cells[2].dataset.miles),
  type: (r) => r.cells[3].textContent.trim(),
  klass: (r) => parseInt(r.cells[4].dataset.klass, 10),
  surface: (r) => r.cells[5].textContent.trim(),
  grade: (r) => r.cells[6].textContent.trim(),
  district: (r) => r.cells[7].textContent.trim(),
  size: (r) => parseInt(r.cells[8].dataset.size, 10),
};

let sortKey = null;
let dir = 1;

function sortBy(key, th) {
  dir = sortKey === key ? -dir : 1;
  sortKey = key;
  for (const other of table.tHead.rows[0].cells) other.setAttribute("aria-sort", "none");
  th.setAttribute("aria-sort", dir === 1 ? "ascending" : "descending");
  const get = keyFor[key];
  const sorted = [...rows].sort((a, b) => {
    const x = get(a);
    const y = get(b);
    if (x === y) return 0;
    // Missing values sort last regardless of direction.
    const xMissing = x === "\\u2014" || Number.isNaN(x);
    const yMissing = y === "\\u2014" || Number.isNaN(y);
    if (xMissing !== yMissing) return xMissing ? 1 : -1;
    return (x > y ? 1 : -1) * dir;
  });
  tbody.append(...sorted);
}

for (const th of table.tHead.rows[0].cells) {
  th.querySelector("button").addEventListener("click", () =>
    sortBy(th.querySelector("button").dataset.key, th)
  );
}

q.addEventListener("input", apply);
typeSel.addEventListener("change", apply);
districtSel.addEventListener("change", apply);

// The table header sticks directly below the controls bar, whose height changes
// as it wraps. Measure it instead of hardcoding an offset.
const controls = document.querySelector(".controls");
function syncStickyOffset() {
  const h = controls.getBoundingClientRect().height;
  document.documentElement.style.setProperty("--controls-h", Math.round(h) + "px");
}
syncStickyOffset();
if (window.ResizeObserver) new ResizeObserver(syncStickyOffset).observe(controls);
else window.addEventListener("resize", syncStickyOffset);

// Link the table back to the hero map.
let lit = null;
function light(cn) {
  if (lit) lit.classList.remove("on");
  lit = cn && document.getElementById("t" + cn);
  if (lit) lit.classList.add("on");
}
tbody.addEventListener("pointerover", (e) => {
  const row = e.target.closest("tr");
  if (row) light(row.dataset.cn);
});
tbody.addEventListener("focusin", (e) => {
  const row = e.target.closest("tr");
  if (row) light(row.dataset.cn);
});
tbody.addEventListener("pointerleave", () => light(null));

// --- preview map ----------------------------------------------------------
// Leaflet is only touched once a trail is actually previewed, so the page
// costs nothing extra until then.
const panel = document.getElementById("map-panel");
const mapTitle = document.getElementById("map-title");
const mapCount = document.getElementById("map-n");
const mapEl = document.getElementById("map");
const mapToggle = document.getElementById("map-toggle");
// Bounds of every trail, baked in at build time, so the map can open on the
// whole forest without fetching any geometry.
const EXTENT = mapEl.dataset.extent.split(",").map(Number);
const COLORS = ["#9c5f28", "#47788f", "#8a3324", "#4a6b2a", "#6b4c93", "#1e3a2c"];
const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

let map = null;
let nextColor = 0;
const drawn = new Map(); // cn -> {group, color, row}

function ensureMap() {
  if (map) return map;
  map = L.map("map", {scrollWheelZoom: false});
  const topo = L.tileLayer("https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png", {
    maxZoom: 17,
    attribution:
      'Map data &copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> ' +
      'contributors, SRTM | Style: <a href="https://opentopomap.org">OpenTopoMap</a> (CC-BY-SA)',
  }).addTo(map);
  const osm = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution:
      '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  });
  L.control.layers({"Topographic": topo, "OpenStreetMap": osm}).addTo(map);
  // Scroll-zoom only once the map has focus, so the page still scrolls past it.
  map.on("focus", () => map.scrollWheelZoom.enable());
  map.on("blur", () => map.scrollWheelZoom.disable());
  // Rectangle selection. Pointer events rather than Leaflet's mouse events, so
  // the drag also works with a finger or a stylus. They no-op unless armed.
  const c = map.getContainer();
  c.addEventListener("pointerdown", onDown);
  c.addEventListener("pointermove", onMove);
  c.addEventListener("pointerup", onUp);
  c.addEventListener("pointercancel", onCancel);
  return map;
}

function fitTo(bounds) {
  if (bounds && bounds.isValid()) {
    map.fitBounds(bounds, {padding: [28, 28], animate: !still, maxZoom: 15});
  }
}

function fullExtent() {
  return L.latLngBounds([[EXTENT[0], EXTENT[1]], [EXTENT[2], EXTENT[3]]]);
}

function allBounds() {
  let b = null;
  for (const {group} of drawn.values()) {
    b = b ? b.extend(group.getBounds()) : L.latLngBounds(group.getBounds());
  }
  return b || fullExtent();
}

// One place to open or close, so the toggle and the panel's own Close button
// never disagree about the state.
function setPanel(open) {
  const wasHidden = panel.hidden;
  panel.hidden = !open;
  mapToggle.setAttribute("aria-expanded", open ? "true" : "false");
  mapToggle.textContent = open ? "Hide map" : "Show map";
  if (!open) return wasHidden;
  ensureMap().invalidateSize();
  if (wasHidden) {
    panel.scrollIntoView({behavior: still ? "auto" : "smooth", block: "start"});
    mapTitle.focus();
  } else {
    const r = panel.getBoundingClientRect();
    if (r.bottom < 80 || r.top > window.innerHeight - 80) {
      panel.scrollIntoView({behavior: still ? "auto" : "smooth", block: "nearest"});
    }
  }
  return wasHidden;
}

function openPanel() {
  return setPanel(true);
}

function esc(s) {
  const d = document.createElement("span");
  d.textContent = s == null ? "" : s;
  return d.innerHTML;
}

// Popup built from the row, so a trail selected by rectangle reads the same as
// one opened by name without needing its GeoJSON fetched.
function popupFor(row, href) {
  const name = row.cells[0].querySelector("a").textContent.trim();
  const miles = Number(row.cells[2].dataset.miles).toFixed(2);
  const type = row.cells[3].textContent.trim();
  const klass = row.cells[4].dataset.klass;
  return '<span class="popup-name">' + esc(name) + "</span>" +
    '<span class="popup-meta">' + miles + " mi &middot; " + esc(type) +
    (klass && klass !== "0" ? " &middot; class " + esc(klass) : "") +
    '<br><a href="' + esc(href) + '" download>Download GeoJSON</a></span>';
}

function lineLayer(latlngs, color) {
  // White casing under the colour keeps the line legible over topo tiles.
  return L.featureGroup([
    L.polyline(latlngs, {color: "#fff", weight: 7, opacity: 0.9}),
    L.polyline(latlngs, {color: color, weight: 3.5, opacity: 1}),
  ]);
}

function setCount() {
  mapCount.textContent = drawn.size;
}

function selectTrail(row, latlngs, full) {
  const cn = row.dataset.cn;
  const href = row.cells[0].querySelector("a").getAttribute("href");
  const existing = drawn.get(cn);
  const color = existing ? existing.color : COLORS[nextColor++ % COLORS.length];
  if (existing) map.removeLayer(existing.group);

  const group = lineLayer(latlngs, color).addTo(map);
  group.bindPopup(popupFor(row, href));
  drawn.set(cn, {group, color, row, full: !!full});

  if (!row.querySelector(".swatch")) {
    const dot = document.createElement("span");
    dot.className = "swatch";
    dot.title = "Selected. Click the name again to remove it.";
    row.cells[0].prepend(dot);
  }
  row.querySelector(".swatch").style.background = color;
  row.classList.add("selected");
  setCount();
  return group;
}

function deselectTrail(cn) {
  const entry = drawn.get(cn);
  if (!entry) return;
  map.removeLayer(entry.group);
  entry.row.querySelector(".swatch")?.remove();
  entry.row.classList.remove("selected");
  drawn.delete(cn);
  setCount();
}

function clearSelection() {
  for (const cn of [...drawn.keys()]) deselectTrail(cn);
  nextColor = 0;
}

function latLngsFromGeoJSON(data) {
  const g = data.features[0].geometry;
  return g.type === "LineString"
    ? g.coordinates.map((c) => [c[1], c[0]])
    : g.coordinates.map((part) => part.map((c) => [c[1], c[0]]));
}

// Clicking a name toggles: an unselected trail is fetched at full resolution
// and added, a selected one is dropped from both the table and the map. A
// rectangle-selected trail therefore reaches full resolution by being clicked
// off and on again.
async function previewTrail(row, href) {
  const cn = row.dataset.cn;
  if (drawn.has(cn)) {
    deselectTrail(cn);
    syncSelectionUi();
    return;
  }
  openPanel();
  let data;
  try {
    const res = await fetch(href);
    if (!res.ok) throw new Error(res.status);
    data = await res.json();
  } catch (err) {
    areaLabel.hidden = false;
    areaLabel.textContent = "could not load that trail";
    return;
  }
  const group = selectTrail(row, latLngsFromGeoJSON(data), true);
  syncSelectionUi();
  fitTo(drawn.size === 1 ? group.getBounds() : allBounds());
}

tbody.addEventListener("click", (e) => {
  const link = e.target.closest(".col-name a");
  if (!link || e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
  e.preventDefault();
  previewTrail(link.closest("tr"), link.getAttribute("href"));
});

// Opens on the whole forest when nothing is drawn, otherwise on what is.
mapToggle.addEventListener("click", () => {
  if (panel.hidden) {
    openPanel();
    fitTo(allBounds());
  } else {
    setPanel(false);
  }
});

document.getElementById("map-clear").addEventListener("click", () => {
  clearSelection();
  clearArea();
  syncSelectionUi();
  fitTo(fullExtent());   // an emptied map should show the forest again
});
document.getElementById("map-close").addEventListener("click", () => {
  setPanel(false);
});

// --- rectangle selection ---------------------------------------------------
// Membership is decided against a simplified geometry index fetched once, so
// selecting an area costs one small request instead of 696 GeoJSON files.
const selectBtn = document.getElementById("map-select");
const areaLabel = document.getElementById("map-area");

let index = null;        // [{cn, b:[s,w,n,e], p:[[[lat,lng],...]]}]
let indexPromise = null;
let arming = false;
let rect = null;         // the drawn rectangle, kept as a record of the area
let dragStart = null;

function loadIndex() {
  if (!indexPromise) {
    // Versioned URL from the page, so it cannot go stale against this script.
    indexPromise = fetch(mapEl.dataset.index || "trails-index.json")
      .then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then((d) => (index = d));
  }
  return indexPromise;
}

// Liang-Barsky: true when the segment touches the axis-aligned box at all.
// Catches trails that cross the box without putting a vertex inside it.
function segHitsBox(x0, y0, x1, y1, xmin, ymin, xmax, ymax) {
  let t0 = 0, t1 = 1;
  const dx = x1 - x0, dy = y1 - y0;
  const p = [-dx, dx, -dy, dy];
  const qq = [x0 - xmin, xmax - x0, y0 - ymin, ymax - y0];
  for (let i = 0; i < 4; i++) {
    if (p[i] === 0) {
      if (qq[i] < 0) return false;      // parallel and outside this edge
    } else {
      const r = qq[i] / p[i];
      if (p[i] < 0) { if (r > t1) return false; if (r > t0) t0 = r; }
      else { if (r < t0) return false; if (r < t1) t1 = r; }
    }
  }
  return true;
}

function trailHitsBox(entry, s, w, n, e) {
  const [bs, bw, bn, be] = entry.b;
  if (bs > n || bn < s || bw > e || be < w) return false;   // cheap reject
  for (const strand of entry.p) {
    for (let i = 1; i < strand.length; i++) {
      const a = strand[i - 1], b = strand[i];
      if (segHitsBox(a[1], a[0], b[1], b[0], w, s, e, n)) return true;
    }
  }
  return false;
}

function clearArea() {
  if (rect) { map.removeLayer(rect); rect = null; }
  areaLabel.hidden = true;
  selectBtn.textContent = "Select area";
  selectBtn.setAttribute("aria-pressed", "false");
  panel.classList.remove("selecting");
}

function armSelect() {
  if (rect) { map.removeLayer(rect); rect = null; }   // one box at a time
  areaLabel.hidden = true;
  arming = true;
  selectBtn.textContent = "Drag on the map";
  selectBtn.setAttribute("aria-pressed", "true");
  panel.classList.add("selecting");
  map.dragging.disable();
  loadIndex().catch(() => {
    areaLabel.hidden = false;
    areaLabel.textContent = "could not load the trail index";
    disarm();
  });
}

function disarm() {
  arming = false;
  panel.classList.remove("selecting");
  map.dragging.enable();
  selectBtn.textContent = "Select area";
  selectBtn.setAttribute("aria-pressed", "false");
}

// A rectangle selects every trail it touches, adding them to the same set that
// clicking a name feeds. Geometry comes from the index, so selecting hundreds
// of trails costs no extra requests; any of them can be upgraded to full
// resolution later by clicking its name.
function applyArea(bounds) {
  const s = bounds.getSouth(), w = bounds.getWest();
  const n = bounds.getNorth(), e = bounds.getEast();
  const hits = (index || []).filter((t) => trailHitsBox(t, s, w, n, e));
  let added = 0;
  for (const t of hits) {
    const row = rowByCn.get(t.cn);
    if (!row || drawn.has(t.cn)) continue;
    selectTrail(row, t.p, false);
    added++;
  }
  areaLabel.hidden = false;
  areaLabel.textContent = hits.length
    ? "+" + added + " from this area" + (added < hits.length
        ? ", " + (hits.length - added) + " already" : "")
    : "no trails in that area";
  syncSelectionUi();
}

// The button is only ever "draw a box" or "stop drawing"; the box that is left
// behind is a record of the last area, dismissed by Escape or by Clear.
selectBtn.addEventListener("click", () => {
  if (arming) return disarm();
  armSelect();
});

// Taking the visible map area needs no drag at all, which is what makes it work
// on a phone: pan and pinch until the map frames the ground you care about,
// then take it. Feeds the same set as the rectangle, so the two compose.
const viewBtn = document.getElementById("map-view");

async function selectView() {
  if (arming) disarm();   // a framed viewport supersedes a half-drawn box
  ensureMap();
  const label = viewBtn.textContent;
  viewBtn.disabled = true;
  viewBtn.textContent = "Loading";
  try {
    await loadIndex();
  } catch (err) {
    areaLabel.hidden = false;
    areaLabel.textContent = "could not load the trail index";
    return;
  } finally {
    viewBtn.disabled = false;
    viewBtn.textContent = label;
  }
  // No rectangle is drawn: the box is the frame already on screen, and one
  // hugging the edges would only be half visible. Any leftover box from a
  // previous drag goes, so what is outlined always matches what was taken.
  if (rect) { map.removeLayer(rect); rect = null; }
  applyArea(map.getBounds());
}

viewBtn.addEventListener("click", selectView);

function evLatLng(e) {
  const r = map.getContainer().getBoundingClientRect();
  return map.containerPointToLatLng([e.clientX - r.left, e.clientY - r.top]);
}

function onDown(e) {
  if (!arming || !e.isPrimary || (e.pointerType === "mouse" && e.button !== 0)) return;
  e.preventDefault();
  // Keeps the drag alive if the pointer leaves the map. Throws NotFoundError
  // for a pointer the browser is not tracking, which must not abort the drag.
  try { e.currentTarget.setPointerCapture(e.pointerId); } catch (_) {}
  dragStart = evLatLng(e);
  rect = L.rectangle(L.latLngBounds(dragStart, dragStart), {
    color: "#9c5f28", weight: 2, dashArray: "5 4", fillOpacity: 0.08,
  }).addTo(map);
}

function onMove(e) {
  if (!arming || !dragStart || !rect) return;
  e.preventDefault();
  rect.setBounds(L.latLngBounds(dragStart, evLatLng(e)));
}

function onUp(e) {
  if (!arming || !dragStart) return;
  e.preventDefault();
  const bounds = L.latLngBounds(dragStart, evLatLng(e));
  dragStart = null;
  disarm();
  // A tap rather than a drag: treat it as a cancel, not an empty selection.
  const px = map.latLngToContainerPoint.bind(map);
  if (px(bounds.getNorthWest()).distanceTo(px(bounds.getSouthEast())) < 12) {
    map.removeLayer(rect);
    rect = null;
    clearArea();
    return;
  }
  applyArea(bounds);
}

function onCancel() {
  if (!dragStart) return;
  dragStart = null;
  if (rect) { map.removeLayer(rect); rect = null; }
  disarm();
}

document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (arming) { if (rect) { map.removeLayer(rect); rect = null; } dragStart = null; disarm(); }
  else if (rect) clearArea();
});
"""


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--shp", type=Path, default=T.SHP)
    p.add_argument("--org", default=T.WMNF_ORG)
    p.add_argument("--docs", type=Path, default=DOCS)
    p.add_argument("--precision", type=int, default=6)
    p.add_argument("--limit", type=int,
                   help="build only the first N trails, for quick visual checks")
    args = p.parse_args()

    spans = T.read_forest(args.shp, args.org)
    trails, tally = T.one_row_per_trail(spans)
    trails = trails.sort_values("TRAIL_NAME", kind="stable").reset_index(drop=True)
    if args.limit:
        trails = trails.head(args.limit).copy()
    print(f"trails: {len(trails)}  (multi-part: {tally['disjoint']})")

    sizes = T.write_per_trail(trails, args.docs / "trails", args.precision)
    print(f"wrote {len(sizes)} GeoJSON files to {args.docs / 'trails'}")

    args.docs.mkdir(parents=True, exist_ok=True)
    # Serve the files as-is instead of running 700 of them through Jekyll.
    (args.docs / ".nojekyll").write_text("")
    ensure_vendor(args.docs)

    hero, hero_verts = hero_svg(trails)
    print(f"hero map: {hero_verts:,} vertices, {len(hero) / 1024:.1f} KB of SVG")

    index, index_pts = trails_index(trails)
    index_json = json.dumps(index, separators=(",", ":"))
    (args.docs / INDEX_FILE).write_text(index_json)
    print(f"area index: {len(index)} trails, {index_pts:,} vertices, "
          f"{len(index_json) / 1024:.1f} KB")

    rows = collect_rows(trails, sizes)
    # Assets are written before the HTML that names them, so their content
    # hashes can go into the URLs.
    (args.docs / "style.css").write_text(STYLE)
    (args.docs / "app.js").write_text(APP_JS)
    assets = {name: content_tag(args.docs / name)
              for name in ("style.css", "app.js", INDEX_FILE)}
    print("asset versions: " + ", ".join(f"{k}?v={v}" for k, v in assets.items()))

    page = render_page(trails, rows, hero, hero_verts, assets)
    (args.docs / "index.html").write_text(page)
    print(f"wrote {args.docs / 'index.html'} ({len(page) / 1024:.1f} KB)")


if __name__ == "__main__":
    main()
