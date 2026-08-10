"""Turn the NFS trails shapefile into one geometry per trail.

The published shapefile is linear-referenced: each row is a BMP-to-EMP milepost
span of a trail, and a trail gets a new row wherever any attribute changes. It
also carries attribute-only rows with null geometry (GIS_MILES == 0) that
duplicate the mapped rows. This module drops the geometry-less rows and stitches
the remaining spans back into a single line per TRAIL_CN.
"""

from __future__ import annotations

import argparse
import gzip
import re
import statistics
from pathlib import Path

import geopandas as gpd
from shapely.geometry import LineString, MultiLineString
from shapely.ops import linemerge

SHP = Path("input/Trans_Trail_NFS_Publish/S_USA.Trans_Trail_NFS_Publish.shp")

# White Mountain NF is region 09, forest 22 in the Forest Service org code.
WMNF_ORG = "0922"

# GeoJSON is defined in WGS84; the shapefile ships as NAD83 (EPSG:4269).
GEOJSON_CRS = 4326

# The published site is the one home for per-trail GeoJSON.
OUT_DIR = Path("docs/trails")

# Sweep files are throwaway, so they stay out of the published tree.
SWEEP_DIR = Path("build/sweep")

# Attributes worth carrying into a trail map viewer.
SLIM_FIELDS = [
    "TRAIL_NAME",
    "TRAIL_NO",
    "TRAIL_TYPE",
    "TRAIL_CLAS",
    "ADMIN_ORG",
    "MANAGING_O",
    "ACCESSIBIL",
    "TRAIL_SURF",
    "TYPICAL_TR",
    "NATIONAL_T",
    "SPECIAL_MG",
    "HIKER_PEDE",
    "BICYCLE_AC",
]

# Lengths are per-span, so they add up over the trail rather than carrying over.
SUM_FIELDS = ["SEGMENT_LE", "GIS_MILES"]

# Adjacent spans in this data meet exactly; 1e-7 degrees is about 1 cm of slack.
JOIN_TOL = 1e-7


def read_forest(shp=SHP, org=WMNF_ORG, engine="pyogrio"):
    """Read one forest's mapped trail spans, dropping the geometry-less rows."""
    gdf = gpd.read_file(shp, where=f"ADMIN_ORG LIKE '{org}%'", engine=engine)
    mapped = gdf[gdf.geometry.notna()]
    return mapped[~mapped.geometry.is_empty].copy()


def _dist(a, b):
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def _line_parts(geoms):
    """Flatten a mix of LineString and MultiLineString into plain LineStrings."""
    parts = []
    for g in geoms:
        if g is None or g.is_empty:
            continue
        if isinstance(g, MultiLineString):
            parts.extend(g.geoms)
        else:
            parts.append(g)
    return parts


def chain_spans(lines, tol=JOIN_TOL):
    """Walk spans head-to-tail in the order given, flipping each as needed.

    The spans arrive in milepost order but not in a consistent direction, so the
    result runs from the trail's BMP end to its EMP end. Returns None when the
    spans do not actually connect, which is the caller's cue to fall back.
    """
    if not lines:
        return None
    first = lines[0]
    if len(lines) > 1:
        # Orient the first span by whichever of its ends faces the second span.
        neighbors = (lines[1].coords[0], lines[1].coords[-1])
        from_tail = min(_dist(first.coords[-1], c) for c in neighbors)
        from_head = min(_dist(first.coords[0], c) for c in neighbors)
        if from_tail > from_head:
            first = first.reverse()
    coords = list(first.coords)
    for line in lines[1:]:
        c = list(line.coords)
        if _dist(coords[-1], c[0]) <= tol:
            coords.extend(c[1:])
        elif _dist(coords[-1], c[-1]) <= tol:
            coords.extend(reversed(c[:-1]))
        else:
            return None
    return LineString(coords)


def one_row_per_trail(spans, slim=True):
    """Collapse milepost spans into a single row and geometry per TRAIL_CN."""
    fields = SLIM_FIELDS if slim else [
        c for c in spans.columns
        if c not in ("geometry", "TRAIL_CN", "BMP", "EMP", *SUM_FIELDS)
    ]
    records = []
    tally = {"chained": 0, "linemerged": 0, "disjoint": 0}
    for cn, group in spans.groupby("TRAIL_CN", sort=True):
        group = group.sort_values("BMP")
        parts = _line_parts(group.geometry)
        geom = chain_spans(parts)
        if geom is not None:
            tally["chained"] += 1
        else:
            geom = linemerge(parts)
            tally["linemerged" if geom.geom_type == "LineString" else "disjoint"] += 1
        # Attributes vary between spans; the longest span is the best single answer.
        rep = group.loc[group["SEGMENT_LE"].fillna(0).idxmax()]
        record = {"TRAIL_CN": cn}
        record.update({f: rep[f] for f in fields if f in group.columns})
        record.update({f: float(group[f].sum()) for f in SUM_FIELDS})
        record["BMP"] = float(group["BMP"].min())
        record["EMP"] = float(group["EMP"].max())
        record["N_SPANS"] = len(group)
        record["geometry"] = geom
        records.append(record)
    trails = gpd.GeoDataFrame(records, geometry="geometry", crs=spans.crs)
    return trails, tally


def n_vertices(geom):
    if geom.geom_type == "LineString":
        return len(geom.coords)
    return sum(len(part.coords) for part in geom.geoms)


def n_parts(geom):
    """Disconnected pieces in a trail's linework; more than 1 means real gaps."""
    return 1 if geom.geom_type == "LineString" else len(geom.geoms)


def trail_filename(row):
    slug = re.sub(r"[^a-z0-9]+", "-", str(row["TRAIL_NAME"]).lower()).strip("-")
    cn = str(row["TRAIL_CN"]).replace(".", "_")
    return f"{slug or 'unnamed'}-{cn}.geojson"


def write_per_trail(trails, out_dir, precision=6):
    """Write one GeoJSON per trail; returns [(filename, bytes, gzip bytes)]."""
    out_dir.mkdir(parents=True, exist_ok=True)
    wgs84 = trails.to_crs(GEOJSON_CRS)
    sizes = []
    for i in range(len(wgs84)):
        one = wgs84.iloc[[i]]
        path = out_dir / trail_filename(one.iloc[0])
        one.to_file(
            path,
            driver="GeoJSON",
            COORDINATE_PRECISION=precision,
            RFC7946="YES",
        )
        raw = path.read_bytes()
        sizes.append((path.name, len(raw), len(gzip.compress(raw, 9))))
    return sizes


def _kb(n):
    return f"{n / 1024:8.1f} KB"


def report_sizes(sizes):
    raw = sorted(s[1] for s in sizes)
    gz = sorted(s[2] for s in sizes)
    q = statistics.quantiles(raw, n=4)
    print(f"files written: {len(sizes)}")
    print(f"  total     {_kb(sum(raw))}   gzipped {_kb(sum(gz))}")
    print(f"  min       {_kb(raw[0])}   gzipped {_kb(gz[0])}")
    print(f"  p25       {_kb(q[0])}")
    print(f"  median    {_kb(statistics.median(raw))}   gzipped {_kb(statistics.median(gz))}")
    print(f"  mean      {_kb(statistics.mean(raw))}")
    print(f"  p75       {_kb(q[2])}")
    print(f"  max       {_kb(raw[-1])}   gzipped {_kb(gz[-1])}")
    print()
    print("largest files:")
    for name, n, g in sorted(sizes, key=lambda s: -s[1])[:5]:
        print(f"  {_kb(n)}  gz {_kb(g)}  {name}")


def sweep_one_trail(spans, sweep_dir=SWEEP_DIR, precisions=(15, 7, 6, 5, 4)):
    """Write one median-sized trail every which way to see what drives file size."""
    slim, _ = one_row_per_trail(spans, slim=True)
    full, _ = one_row_per_trail(spans, slim=False)
    order = sorted(range(len(slim)), key=lambda i: n_vertices(slim.geometry.iloc[i]))
    pick = order[len(order) // 2]
    row = slim.iloc[pick]
    print(f"typical trail: {row['TRAIL_NAME']} ({row['TRAIL_CN']})")
    print(f"  {row['SEGMENT_LE']:.2f} mi, {row['N_SPANS']} spans, "
          f"{n_vertices(row.geometry)} vertices")
    print()
    sweep_dir.mkdir(parents=True, exist_ok=True)
    print(f"{'precision':>9}  {'slim (13 attrs)':>22}  {'all (100+ attrs)':>22}")
    for precision in precisions:
        cells = []
        for label, gdf in (("slim", slim), ("full", full)):
            path = sweep_dir / f"{label}-p{precision}.geojson"
            one = gdf.iloc[[pick]].to_crs(GEOJSON_CRS)
            one.to_file(path, driver="GeoJSON",
                        COORDINATE_PRECISION=precision, RFC7946="YES")
            raw = path.read_bytes()
            cells.append(f"{len(raw) / 1024:7.1f} KB (gz {len(gzip.compress(raw, 9)) / 1024:5.1f})")
        note = "  <- full float" if precision == 15 else ""
        print(f"{precision:>9}  {cells[0]:>22}  {cells[1]:>22}{note}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--shp", type=Path, default=SHP)
    p.add_argument("--org", default=WMNF_ORG, help="ADMIN_ORG prefix (default WMNF)")
    p.add_argument("--out", type=Path, default=OUT_DIR,
                   help=f"where per-trail GeoJSON goes (default {OUT_DIR})")
    p.add_argument("--sweep-out", type=Path, default=SWEEP_DIR,
                   help=f"where --sweep writes its throwaway files (default {SWEEP_DIR})")
    p.add_argument("--precision", type=int, default=6,
                   help="GeoJSON coordinate decimal places (6 is about 11 cm)")
    p.add_argument("--all-fields", action="store_true",
                   help="keep all 100+ shapefile attributes instead of a slim set")
    p.add_argument("--engine", default="pyogrio", choices=["pyogrio", "fiona"])
    p.add_argument("--sweep", action="store_true",
                   help="size one typical trail across precisions and attribute sets")
    args = p.parse_args()

    spans = read_forest(args.shp, args.org, args.engine)
    if args.sweep:
        sweep_one_trail(spans, args.sweep_out)
        return

    trails, tally = one_row_per_trail(spans, slim=not args.all_fields)
    print(f"mapped spans: {len(spans)}  ->  trails: {len(trails)}")
    print(f"  stitched in milepost order : {tally['chained']}")
    print(f"  linemerge fallback (1 line): {tally['linemerged']}")
    print(f"  left as MultiLineString    : {tally['disjoint']}")
    print(f"  single LineString overall  : "
          f"{(trails.geometry.geom_type == 'LineString').sum()} of {len(trails)}")
    verts = [n_vertices(g) for g in trails.geometry]
    print(f"  vertices: {sum(verts)} total, median {int(statistics.median(verts))} per trail, "
          f"max {max(verts)}")
    print()
    sizes = write_per_trail(trails, args.out, args.precision)
    report_sizes(sizes)


if __name__ == "__main__":
    main()
