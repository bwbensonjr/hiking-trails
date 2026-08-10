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
