// Progressive enhancement: the table is already complete in the HTML.
const table = document.getElementById("trails");
const tbody = table.tBodies[0];
const rows = [...tbody.rows];
const q = document.getElementById("q");
const typeSel = document.getElementById("type");
const districtSel = document.getElementById("district");
const shown = document.getElementById("shown");
const empty = document.querySelector(".empty");

function apply() {
  const term = q.value.trim().toLowerCase();
  const type = typeSel.value;
  const district = districtSel.value;
  let n = 0;
  for (const row of rows) {
    const hit =
      (!term || row.dataset.search.includes(term)) &&
      (!type || row.dataset.type === type) &&
      (!district || row.dataset.district === district);
    row.hidden = !hit;
    if (hit) n++;
  }
  shown.textContent = n;
  empty.hidden = n > 0;
}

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
    const xMissing = x === "\u2014" || Number.isNaN(x);
    const yMissing = y === "\u2014" || Number.isNaN(y);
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

function removeTrail(cn) {
  const entry = drawn.get(cn);
  if (!entry) return;
  map.removeLayer(entry.group);
  entry.row.querySelector(".swatch")?.remove();
  drawn.delete(cn);
  mapCount.textContent = drawn.size;
}

async function previewTrail(row, href) {
  const cn = row.dataset.cn;
  openPanel();
  if (drawn.has(cn)) {          // already shown: re-centre rather than duplicate
    fitTo(drawn.get(cn).group.getBounds());
    return;
  }
  let data;
  try {
    const res = await fetch(href);
    if (!res.ok) throw new Error(res.status);
    data = await res.json();
  } catch (err) {
    mapCount.textContent = drawn.size + " on the map (one failed to load)";
    return;
  }
  const color = COLORS[nextColor++ % COLORS.length];
  const p = data.features[0].properties;
  // White casing under the colour keeps the line legible over topo tiles.
  const group = L.layerGroup([
    L.geoJSON(data, {style: {color: "#fff", weight: 7, opacity: 0.9}}),
    L.geoJSON(data, {style: {color: color, weight: 3.5, opacity: 1}}),
  ]).addTo(map);
  group.getBounds = () => L.geoJSON(data).getBounds();
  group.bindPopup(
    '<span class="popup-name">' + p.TRAIL_NAME + "</span>" +
    '<span class="popup-meta">' +
    Number(p.SEGMENT_LE).toFixed(2) + " mi &middot; " +
    (p.TRAIL_TYPE || "") + (p.TRAIL_CLAS ? " &middot; class " + p.TRAIL_CLAS : "") +
    "<br><a href=\"" + href + '" download>Download GeoJSON</a></span>'
  );
  drawn.set(cn, {group, color, row});
  mapCount.textContent = drawn.size;

  const dot = document.createElement("span");
  dot.className = "swatch";
  dot.style.background = color;
  dot.title = "Shown on the map. Click the name again to re-centre.";
  row.cells[0].prepend(dot);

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
  for (const cn of [...drawn.keys()]) removeTrail(cn);
  nextColor = 0;
  fitTo(fullExtent());   // an emptied map should show the forest again
});
document.getElementById("map-close").addEventListener("click", () => {
  setPanel(false);
});
