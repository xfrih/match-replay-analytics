// Small shared helpers: DOM, formatting, tooltip, geometry, theme colours.

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

/** Create an element; text is set with textContent (labels come from data). */
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k === "style" && typeof v === "object") Object.assign(node.style, v);
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) if (c != null) node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return node;
}

const SVG_NS = "http://www.w3.org/2000/svg";
export function svg(tag, attrs = {}, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const c of children.flat()) if (c != null) node.append(c);
  return node;
}

/** Team names of the loaded game; updated in place by setTeams() so imports stay live. */
export const TEAM_NAME = { home: "Home", away: "Away" };

/** Three-letter codes for the score bug ("TSU" / "TSB"); the second team's changes if they clash. */
export const TEAM_CODE = { home: "HOM", away: "AWY" };

export function setTeams(meta) {
  for (const team of ["home", "away"]) TEAM_NAME[team] = meta.teams?.[team]?.name || (team === "home" ? "Home" : "Away");
  for (const node of document.querySelectorAll("[data-team-name]")) node.textContent = TEAM_NAME[node.dataset.teamName];
  const letters = (name) => name.toUpperCase().replace(/[^A-Z0-9]/g, "");
  const [h, a] = [letters(TEAM_NAME.home), letters(TEAM_NAME.away)];
  TEAM_CODE.home = h.slice(0, 3) || "HOM";
  TEAM_CODE.away = a.slice(0, 3) || "AWY";
  if (TEAM_CODE.away === TEAM_CODE.home) TEAM_CODE.away = (a.slice(0, 2) + a.slice(-1)) || "AWY";
  for (const node of document.querySelectorAll("[data-team-code]")) node.textContent = TEAM_CODE[node.dataset.teamCode];
}

/** True if the loaded game's source cannot provide `metric` (see export.py `missing_metrics`). */
export const isMissing = (game, metric) => (game.meta.missing_metrics || []).includes(metric);
export const teamColor = (team) => `var(--${team})`;

export const fmt = {
  int: (v) => (v == null ? "–" : Math.round(v).toLocaleString("en-US")),
  dec1: (v) => (v == null ? "–" : v.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 })),
  pct: (v) => (v == null || Number.isNaN(v) ? "–" : `${Math.round(v * 100)}%`),
  km: (m) => (m == null ? "–" : (m / 1000).toFixed(1)),
};

/** Read the theme's colours (canvas cannot use CSS variables directly). The canvases sit on the
 * dark stage, whose scope sets the dark steps of the tokens, so read them at the replay pitch. */
export function themeColors() {
  const cs = getComputedStyle(document.getElementById("pitch") || document.documentElement);
  const get = (name) => cs.getPropertyValue(name).trim();
  return {
    home: get("--home"), away: get("--away"), pitch: get("--pitch"), stripe: get("--pitch-stripe"),
    line: get("--pitch-line"), ball: get("--ball"), ballRing: get("--ball-ring"), text: get("--text"),
    text2: get("--text-2"), surface: get("--surface"), onFill: get("--on-fill"), accent: get("--accent"),
  };
}

/** Hex or rgb(a) colour with a new alpha. */
export function withAlpha(color, alpha) {
  if (color.startsWith("#")) {
    const h = color.length === 4 ? color.replace(/#(.)(.)(.)/, "#$1$1$2$2$3$3") : color;
    const n = parseInt(h.slice(1, 7), 16);
    return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${alpha})`;
  }
  const m = color.match(/rgba?\(([^)]+)\)/);
  if (!m) return color;
  const [r, g, b] = m[1].split(",").map((s) => s.trim());
  return `rgba(${r},${g},${b},${alpha})`;
}

/** Convex hull (Andrew's monotone chain) of [[x,y],...]. */
export function convexHull(points) {
  const pts = points.slice().sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  if (pts.length < 3) return pts;
  const cross = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lower = [], upper = [];
  for (const p of pts) {
    while (lower.length >= 2 && cross(lower[lower.length - 2], lower[lower.length - 1], p) <= 0) lower.pop();
    lower.push(p);
  }
  for (let i = pts.length - 1; i >= 0; i--) {
    const p = pts[i];
    while (upper.length >= 2 && cross(upper[upper.length - 2], upper[upper.length - 1], p) <= 0) upper.pop();
    upper.push(p);
  }
  return lower.slice(0, -1).concat(upper.slice(0, -1));
}

// ------------------------------------------------------------------ tooltip
const tip = () => document.getElementById("tooltip");

/** rows: [{color, value, label}] — value leads, label follows; line keys, not boxes. */
export function showTooltip(clientX, clientY, title, rows = []) {
  const t = tip();
  t.replaceChildren();
  if (title) t.append(el("div", { class: "tt-title", text: title }));
  for (const r of rows) {
    const row = el("div", { class: "tt-row" });
    if (r.color) row.append(el("span", { class: "line-key", style: { background: r.color } }));
    row.append(el("b", { text: r.value }));
    if (r.label) row.append(el("span", { text: r.label }));
    t.append(row);
  }
  t.hidden = false;
  const pad = 14, w = t.offsetWidth, h = t.offsetHeight;
  let x = clientX + pad, y = clientY + pad;
  if (x + w > window.innerWidth - 8) x = clientX - w - pad;
  if (y + h > window.innerHeight - 8) y = clientY - h - pad;
  t.style.left = `${Math.max(8, x)}px`;
  t.style.top = `${Math.max(8, y)}px`;
}

export function hideTooltip() { tip().hidden = true; }

/** Attach hover + focus tooltips to an element. */
export function bindTooltip(node, contentFn) {
  node.setAttribute("tabindex", "0");
  const show = (x, y) => { const c = contentFn(); showTooltip(x, y, c.title, c.rows); };
  node.addEventListener("pointermove", (e) => show(e.clientX, e.clientY));
  node.addEventListener("pointerleave", hideTooltip);
  node.addEventListener("focus", () => { const r = node.getBoundingClientRect(); show(r.right, r.top); });
  node.addEventListener("blur", hideTooltip);
}

export function niceTicks(min, max, count = 5) {
  if (min === max) { max = min + 1; }
  const span = max - min;
  const step0 = span / count;
  const mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= count) || 10 * mag;
  const lo = Math.floor(min / step) * step, hi = Math.ceil(max / step) * step;
  const ticks = [];
  for (let v = lo; v <= hi + step / 2; v += step) ticks.push(Math.round(v * 1e6) / 1e6);
  return ticks;
}
