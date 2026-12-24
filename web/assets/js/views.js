// Dashboard sections: match header, findings, match flow, team shape, passing networks,
// shot map, player table + detail. Each render* function takes the loaded Game.

import { lineChart, dataTable } from "./charts.js";
import { svgPitch, attackArrow, W, L } from "./pitch.js";
import { $, $$, el, svg, fmt, TEAM_NAME, teamColor, bindTooltip, convexHull, isMissing } from "./util.js";

const TEAMS = ["home", "away"];

/** Push apart nodes that overlap (display only; positions in metres). nodes: [{x, y, r}]. */
function relax(nodes, pad = 0.35, iterations = 40) {
  const out = nodes.map((n) => ({ ...n }));
  for (let it = 0; it < iterations; it++) {
    let moved = false;
    for (let i = 0; i < out.length; i++) {
      for (let j = i + 1; j < out.length; j++) {
        const a = out[i], b = out[j];
        let dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy);
        const min = a.r + b.r + pad;
        if (d >= min) continue;
        if (d < 1e-6) { dx = 1; dy = 0; d = 1; }
        const push = (min - d) / 2;
        a.x -= (dx / d) * push; a.y -= (dy / d) * push;
        b.x += (dx / d) * push; b.y += (dy / d) * push;
        moved = true;
      }
    }
    if (!moved) break;
  }
  return out;
}

/** 3x3 binomial blur of a grid ([rows][cols]); edges renormalised. Display smoothing only. */
function blur(grid) {
  const k = [1, 2, 1], rows = grid.length, cols = grid[0].length;
  return grid.map((row, r) => row.map((_, c) => {
    let sum = 0, wsum = 0;
    for (let dr = -1; dr <= 1; dr++) for (let dc = -1; dc <= 1; dc++) {
      const rr = r + dr, cc = c + dc;
      if (rr < 0 || cc < 0 || rr >= rows || cc >= cols) continue;
      const w = k[dr + 1] * k[dc + 1];
      sum += grid[rr][cc] * w; wsum += w;
    }
    return sum / wsum;
  }));
}

const minuteRange = (a, b) => `${Math.round(a)}'–${Math.round(b)}'`;

/** "2023-11-25 10:00:00+09:00" -> "25 Nov 2023" (the local date of the match). */
function matchDate(text) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(text || "");
  if (!m) return "";
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return `${Number(m[3])} ${months[Number(m[2]) - 1]} ${m[1]}`;
}

/** Player label: shirt number plus position ("#7 CAM"), or "#7" when the source has none. */
export const playerLabel = (p) => `#${p.jersey}${p.position ? ` ${p.position}` : p.gk || p.is_gk ? " GK" : ""}`;

// ------------------------------------------------------------------ source + method notes
export function renderSource(game) {
  const src = game.meta.source || {};
  const date = matchDate(src.kickoff_local);
  const crumbs = [src.name || "Tracking data", game.meta.short_label || game.meta.label, date].filter(Boolean);
  $("#eyebrow").replaceChildren(...crumbs.flatMap((c, i) => [i ? el("span", { class: "sep", "aria-hidden": "true", text: "/" }) : null, el("span", { text: c })]).filter(Boolean));
  $("#match-date").textContent = ["Full time", date].filter(Boolean).join(" · ");
  document.title = `${game.meta.short_label || game.meta.label} · Match Replay Analytics`;
  const method = src.method || {};
  for (const node of $$("[data-method]")) {
    if (node.dataset.fallback == null) node.dataset.fallback = node.textContent; // the page's own text
    node.textContent = method[node.dataset.method] || node.dataset.fallback;
  }
  const cite = $("#method-citation");
  cite.hidden = !src.citation;
  if (src.citation) {
    cite.replaceChildren(el("b", { text: "Data credit. " }), `${src.citation} `,
      el("a", { href: src.url, text: src.name }), src.license ? ` (${src.license}).` : ".");
  }
}

// ------------------------------------------------------------------ header
/** Scoreboard: full team names, the score and each side's scorers with their minutes. */
export function renderHeader(game) {
  const t = game.stats.team;
  $("#score").textContent = `${t.home.goals} – ${t.away.goals}`;
  for (const node of document.querySelectorAll("[data-team-full]")) {
    const team = node.dataset.teamFull;
    node.textContent = game.meta.teams?.[team]?.full_name || TEAM_NAME[team];
  }
  for (const team of TEAMS) {
    const goals = game.stats.key_events.filter((e) => e.kind === "goal" && e.team === team);
    const byPlayer = new Map();
    for (const e of goals) {
      const key = e.player ?? "?";
      if (!byPlayer.has(key)) byPlayer.set(key, []);
      byPlayer.get(key).push(e.clock);
    }
    $(`#scorers-${team}`).replaceChildren(...[...byPlayer].map(([jersey, clocks]) => {
      const p = jersey === "?" ? null : game.player(team, jersey);
      return el("li", { text: `${p ? playerLabel(p) : `#${jersey}`} ${clocks.join(", ")}` });
    }));
  }
}

// ------------------------------------------------------------------ findings
const METRIC_TARGET = { overview: "#overview", shape: "#shape", timeline: "#flow", players: "#players", network: "#network" };

export function renderInsights(game) {
  $("#insights").replaceChildren(...game.stats.insights.map((it, i) =>
    el("article", { class: "card insight" },
      el("div", { class: "num", text: String(i + 1).padStart(2, "0") }),
      el("h3", { text: it.title }),
      el("p", { text: it.text }),
      el("a", { href: METRIC_TARGET[it.metric] || "#", text: "See the evidence →" }))));
}

// ------------------------------------------------------------------ match flow
const FLOW = {
  possession: { f: (v) => `${Math.round(v * 100)}%`, yMin: 0, yMax: 1, ref: { value: 0.5, label: "50%" },
    note: "Share of the time either team had the ball (dead-ball time excluded)." },
  distance_per_min: { f: (v) => fmt.int(v), note: "All players of the team combined, per minute played in the window." },
  hsr_per_min: { f: (v) => fmt.int(v), note: "Distance above 19.8 km/h, all players combined, per minute." },
  area_out: { f: (v) => fmt.int(v), note: "Convex-hull area of the 10 outfield players while defending. Lower = more compact." },
  def_line_out: { f: (v) => fmt.int(v), note: "Mean distance of the four deepest outfield players from their own goal line while defending." },
  passes: { f: (v) => fmt.int(v), yMin: 0, note: "Completed passes in the window." },
};

let flowChart = null;

export function renderFlow(game) {
  const select = $("#flow-metric");
  const host = $("#flow-chart");
  const toggle = $('[data-table-for="flow-chart"]');
  const tl = game.stats.timeline;
  const bins = [...new Set(tl.map((r) => r.bin))].sort((a, b) => a - b);
  const label = (b) => {
    const r = tl.find((x) => x.bin === b);
    return `${r.start_minute}'`;
  };
  const range = (b) => {
    const r = tl.find((x) => x.bin === b);
    const last = b === 8 || b === bins[bins.length - 1];
    return `${r.start_minute}–${last ? `${r.start_minute + 5}+` : r.start_minute + 5}'`;
  };
  const breakAfter = bins.indexOf(8) >= 0 && bins.length > 9 ? bins.indexOf(8) : null;

  const draw = () => {
    const metric = select.value, cfg = FLOW[metric];
    const series = TEAMS.map((team) => ({
      name: TEAM_NAME[team], color: teamColor(team),
      values: bins.map((b) => tl.find((r) => r.bin === b && r.team === team)?.[metric] ?? null),
    }));
    $("#flow-legend").replaceChildren(...series.map((s) =>
      el("span", {}, el("span", { class: "line-key", style: { background: s.color } }), s.name)));
    $("#flow-note").textContent = cfg.note;
    flowChart?.disconnect();
    if (toggle.getAttribute("aria-pressed") === "true") {
      host.dataset.tableView = "1";
      host.replaceChildren(dataTable(["Window", TEAM_NAME.home, TEAM_NAME.away],
        bins.map((b, i) => [range(b), cfg.f(series[0].values[i] ?? NaN), cfg.f(series[1].values[i] ?? NaN)])));
      return;
    }
    delete host.dataset.tableView;
    flowChart = lineChart(host, {
      xLabels: bins.map(label), series, yFormat: cfg.f, yMin: cfg.yMin, yMax: cfg.yMax, ref: cfg.ref,
      breakAfter, tickEvery: bins.map((_, i) => i).filter((i) => (breakAfter == null || i <= breakAfter ? i : i - breakAfter - 1) % 2 === 0),
      tooltipTitle: (i) => `Minutes ${range(bins[i])}`, ariaLabel: select.selectedOptions[0].text,
    });
  };
  select.onchange = draw;
  toggle.onclick = () => { toggle.setAttribute("aria-pressed", String(toggle.getAttribute("aria-pressed") !== "true")); draw(); };
  draw();
}

// ------------------------------------------------------------------ team shape
export function renderShape(game) {
  const phaseButtons = $$("#shape-phase button");
  const draw = (phase) => {
    phaseButtons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.phase === phase)));
    $("#shape-pitches").replaceChildren(...TEAMS.map((team) => {
      const rows = game.stats.avg_positions.filter((r) => r.team === team && r.phase === phase);
      const shown = relax(rows.map((r) => ({ ...r, r: 2.2 })));
      const span = rows.length ? ` · lineup of ${minuteRange(rows[0].from_minute, rows[0].until_minute)}` : "";
      const pitch = svgPitch({ caption: `${TEAM_NAME[team]} · ${phase === "in" ? "in" : "out of"} possession${span}` });
      attackArrow(pitch);
      const outfield = rows.filter((r) => !game.playerById[r.player_id].gk).map((r) => [r.x, -r.y]);
      const hull = convexHull(outfield);
      if (hull.length >= 3) {
        pitch.layer.append(svg("polygon", {
          points: hull.map((p) => p.join(",")).join(" "),
          style: `fill:${teamColor(team)};fill-opacity:0.12;stroke:${teamColor(team)};stroke-width:0.3`,
        }));
      }
      for (const r of shown) {
        const p = game.playerById[r.player_id];
        const g = svg("g", { class: "node" },
          svg("circle", { cx: r.x, cy: -r.y, r: 2.2, style: `fill:${teamColor(team)};stroke:var(--chart-pitch);stroke-width:0.45` }),
          svg("text", { x: r.x, y: -r.y + 0.8, "text-anchor": "middle", text: String(p.jersey) }));
        bindTooltip(g, () => ({
          title: `${playerLabel(p)} · ${TEAM_NAME[team]}`,
          rows: [{ value: `${fmt.int(r.x + L / 2)} m`, label: "from own goal" },
            { value: `${fmt.int(Math.abs(r.y))} m`, label: r.y >= 0 ? "left of centre" : "right of centre" }],
        }));
        pitch.layer.append(g);
      }
      return el("div", { class: "card" }, pitch.root);
    }));
  };
  phaseButtons.forEach((b) => { b.onclick = () => draw(b.dataset.phase); });
  draw(phaseButtons.find((b) => b.getAttribute("aria-pressed") === "true")?.dataset.phase || "in");

  const sp = game.stats.shape_phase;
  const metrics = [
    ["Width (m)", "width"], ["Depth (m)", "depth"], ["Hull area (m²)", "area"],
    ["Defensive line (m from goal)", "def_line_m"], ["Team centroid (m from goal)", "centroid_x"],
    ["Spread around centroid (m)", "stretch"],
  ];
  $("#shape-table").replaceChildren(dataTable(
    ["Metric (outfield players, mean)", ...TEAMS.flatMap((t) => [`${TEAM_NAME[t]} · in`, `${TEAM_NAME[t]} · out`])],
    metrics.map(([lab, key]) => [lab, ...TEAMS.flatMap((t) => ["in", "out"].map((ph) => fmt.dec1(sp[t][ph][key])))])));
}

// ------------------------------------------------------------------ passing network
export function renderNetworks(game) {
  $("#networks").replaceChildren(...TEAMS.map((team) => {
    const net = game.stats.pass_networks[team];
    const pitch = svgPitch({ caption: `${TEAM_NAME[team]} · ${net.passes} passes · lineup of ${minuteRange(net.from_minute, net.until_minute)}` });
    attackArrow(pitch);
    const maxCount = Math.max(1, ...net.edges.map((e) => e.count));
    const maxInv = Math.max(1, ...net.nodes.map((n) => n.involvement));
    const radius = (n) => 1.6 + 1.6 * Math.sqrt(n.involvement / maxInv);
    const placed = relax(net.nodes.map((n) => ({ ...n, r: radius(n) })), 0.25);
    const pos = Object.fromEntries(placed.map((n) => [n.id, n]));
    for (const e of [...net.edges].sort((a, b) => a.count - b.count)) {
      const a = pos[e.a], b = pos[e.b];
      const line = svg("line", {
        x1: a.x, y1: -a.y, x2: b.x, y2: -b.y,
        style: `stroke:${teamColor(team)};stroke-opacity:${0.25 + 0.55 * (e.count / maxCount)};stroke-width:${0.3 + 1.6 * (e.count / maxCount)};stroke-linecap:round`,
      });
      // wider invisible hit line
      const hit = svg("line", { x1: a.x, y1: -a.y, x2: b.x, y2: -b.y, style: "stroke:transparent;stroke-width:2.4" });
      const g = svg("g", {}, line, hit);
      bindTooltip(g, () => ({ title: `#${a.jersey} ↔ #${b.jersey}`, rows: [{ color: teamColor(team), value: String(e.count), label: "passes" }] }));
      pitch.layer.append(g);
    }
    for (const n of placed) {
      const r = n.r;
      const g = svg("g", {},
        svg("circle", { cx: n.x, cy: -n.y, r, style: `fill:${teamColor(team)};stroke:var(--chart-pitch);stroke-width:0.45` }),
        svg("text", { x: n.x, y: -n.y + 0.8, "text-anchor": "middle", text: String(n.jersey) }));
      bindTooltip(g, () => ({ title: `#${n.jersey} · ${TEAM_NAME[team]}`, rows: [{ value: String(n.involvement), label: "passes made + received" }] }));
      pitch.layer.append(g);
    }
    const top = [...net.edges].sort((a, b) => b.count - a.count).slice(0, 3)
      .map((e) => `#${pos[e.a].jersey}–#${pos[e.b].jersey} (${e.count})`).join(", ");
    return el("div", { class: "card" }, pitch.root,
      el("p", { class: "small muted", style: { margin: "8px 0 0" }, text: `Strongest links: ${top || "none"}` }));
  }));
}

// ------------------------------------------------------------------ shots
export function renderShots(game) {
  const pitch = svgPitch();
  pitch.root.append(svg("text", { class: "caption", x: -L / 2, y: W / 2 + 1.9, text: `← ${TEAM_NAME.away} attacks` }),
    svg("text", { class: "caption", x: L / 2, y: W / 2 + 1.9, "text-anchor": "end", text: `${TEAM_NAME.home} attacks →` }));
  const bodyPart = !isMissing(game, "shot_body_part");
  const shots = [...game.stats.shots].sort((a, b) => a.goal - b.goal); // goals on top
  for (const s of shots) {
    const flip = s.team === "home" ? 1 : -1;
    const x = s.start_xa * flip, y = -s.start_ya * flip;
    const c = teamColor(s.team);
    const mark = s.goal
      ? svg("circle", { cx: x, cy: y, r: 1.4, style: `fill:${c};stroke:var(--chart-pitch);stroke-width:0.4` })
      : svg("circle", { cx: x, cy: y, r: 1.1, style: `fill:var(--chart-pitch);fill-opacity:0.6;stroke:${c};stroke-width:0.45` });
    const hit = svg("circle", { cx: x, cy: y, r: 2.4, style: "fill:transparent" });
    const g = svg("g", { style: "cursor:pointer" }, mark, hit);
    bindTooltip(g, () => ({
      title: `${TEAM_NAME[s.team]} · #${s.jersey} · ${Math.floor(s.minute)}'`,
      rows: [{ color: c, value: s.goal ? "Goal" : s.subtype.toLowerCase().replace(/-/g, ", ") || "Shot", label: "" },
        { value: `${fmt.dec1(s.distance_m)} m`, label: "from goal centre" },
        ...(bodyPart ? [{ value: s.header ? "Header" : "Foot", label: "" }] : [])],
    }));
    g.addEventListener("click", () => window.dispatchEvent(new CustomEvent("replay:seek", { detail: Math.max(0, Math.floor(s.start_frame / game.meta.step) - 5 * game.fps) })));
    pitch.layer.append(g);
  }
  $("#shotmap").replaceChildren(pitch.root,
    el("p", { class: "small muted", style: { margin: "8px 0 0" }, text: "Click a shot to watch it in the replay (from 5 s before)." }));
}

// ------------------------------------------------------------------ players
const COLUMNS = [
  { key: "jersey", label: "Player", f: (v) => v, l: true },
  { key: "minutes", label: "Min", f: fmt.int },
  { key: "distance_m", label: "Dist km", f: fmt.km },
  { key: "distance_per90_m", label: "km/90", f: fmt.km },
  { key: "top_speed_kmh", label: "Top km/h", f: fmt.dec1 },
  { key: "sprints", label: "Sprints", f: fmt.int },
  { key: "hsr_m", label: "HSR m", f: fmt.int },
  { key: "passes", label: "Passes", f: fmt.int },
  { key: "pass_accuracy", label: "Acc", f: fmt.pct },
  { key: "progressive_passes", label: "Prog", f: fmt.int },
  { key: "shots", label: "Shots", f: fmt.int },
  { key: "goals", label: "Goals", f: fmt.int },
];

export function renderPlayers(game) {
  let sortKey = "distance_m", asc = false, teamFilter = "all";
  let selected = [...game.stats.players].sort((a, b) => b.distance_m - a.distance_m)[0].player_id;
  const host = $("#player-table");

  const drawTable = () => {
    const rows = game.stats.players
      .filter((p) => p.minutes > 0 && (teamFilter === "all" || p.team === teamFilter))
      .sort((a, b) => {
        const va = a[sortKey] ?? -1, vb = b[sortKey] ?? -1;
        return (va < vb ? -1 : va > vb ? 1 : 0) * (asc ? 1 : -1);
      });
    const head = el("tr", {}, ...COLUMNS.map((c) => {
      const th = el("th", { class: c.l ? "l" : "", scope: "col" },
        el("button", { type: "button", text: c.label, onclick: () => { if (sortKey === c.key) asc = !asc; else { sortKey = c.key; asc = c.l; } drawTable(); } }));
      if (sortKey === c.key) th.setAttribute("aria-sort", asc ? "ascending" : "descending");
      return th;
    }));
    const body = rows.map((p) => {
      const tr = el("tr", { "aria-selected": String(p.player_id === selected), tabindex: 0 },
        ...COLUMNS.map((c) => {
          const td = el("td", { class: c.l ? "l" : "" });
          if (c.key === "jersey") {
            td.append(el("span", { class: `key ${p.team}`, title: TEAM_NAME[p.team] }), playerLabel(p));
            td.setAttribute("aria-label", `${TEAM_NAME[p.team]} ${playerLabel(p)}`);
          }
          else td.textContent = c.f(p[c.key]);
          return td;
        }));
      const pick = () => { selected = p.player_id; drawTable(); drawDetail(); };
      tr.addEventListener("click", pick);
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } });
      return tr;
    });
    host.replaceChildren(el("table", {}, el("thead", {}, head), el("tbody", {}, ...body)));
  };

  const drawDetail = () => {
    const p = game.stats.players.find((x) => x.player_id === selected);
    const rawHeat = game.stats.heatmaps.players[p.player_id];
    const heat = rawHeat ? blur(rawHeat) : null;
    const pitch = svgPitch();
    attackArrow(pitch);
    if (heat) {
      const bx = game.stats.heatmaps.bins_x, by = game.stats.heatmaps.bins_y;
      const cw = L / bx, ch = W / by;
      const max = Math.max(...heat.flat());
      heat.forEach((row, r) => row.forEach((v, c) => {
        if (v < 0.06 * max) return; // fleeting visits are noise
        const x = -L / 2 + c * cw, yTop = W / 2 - (r + 1) * ch;
        const rect = svg("rect", { x, y: yTop, width: cw, height: ch, style: `fill:${teamColor(p.team)};fill-opacity:${(0.9 * Math.pow(v / max, 0.75)).toFixed(3)}` });
        const rawV = rawHeat[r][c];
        bindTooltip(rect, () => ({ title: `#${p.jersey} · 5 × 4.9 m cell`, rows: [{ value: `${fmt.int(rawV)} s`, label: "spent here" }] }));
        rect.removeAttribute("tabindex"); // 294 cells: pointer-only, the mini stats carry the summary
        pitch.layer.append(rect);
      }));
    }
    const zones = game.stats.definitions.speed_zones_kmh;
    const zoneMax = Math.max(...zones.map(([z]) => p[`dist_${z}_m`]));
    const zoneNames = { walk: "Walk", jog: "Jog", run: "Run", hsr: "High-speed", sprint: "Sprint" };
    const zoneRows = zones.map(([z, lo, hi]) => {
      const v = p[`dist_${z}_m`];
      return el("div", { style: { display: "grid", gridTemplateColumns: "118px 1fr 56px", alignItems: "center", gap: "8px", fontSize: "13px" } },
        el("span", { class: "muted", text: `${zoneNames[z]} ${hi == null ? `>${lo.toFixed(0)}` : `${lo.toFixed(0)}–${hi.toFixed(0)}`}` }),
        el("span", { style: { display: "block", height: "12px" } },
          el("span", { style: { display: "block", height: "12px", width: `${(v / zoneMax) * 100}%`, background: teamColor(p.team), borderRadius: "0 4px 4px 0", minWidth: v > 0 ? "2px" : "0" } })),
        el("span", { style: { textAlign: "right", fontVariantNumeric: "tabular-nums" }, text: `${fmt.int(v)} m` }));
    });
    $("#player-detail").replaceChildren(
      el("h3", {}, el("span", { class: `key ${p.team}` }), `#${p.jersey} · ${TEAM_NAME[p.team]}${p.is_gk ? " · Goalkeeper" : p.position ? ` · ${p.position}` : ""}`),
      el("div", { class: "small muted", text: `${fmt.int(p.minutes)} minutes${p.is_starter ? "" : " · substitute"}` }),
      el("div", { class: "mini-stats" },
        ...[[`${fmt.km(p.distance_m)} km`, "distance"], [`${fmt.dec1(p.top_speed_kmh)}`, "top km/h"], [fmt.int(p.sprints), "sprints"],
          [fmt.int(p.passes), "passes"], [fmt.pct(p.pass_accuracy), "pass accuracy"], [fmt.int(p.progressive_passes), "progressive"]]
          .map(([v, l]) => el("div", {}, el("b", { text: v }), el("span", { text: l })))),
      el("div", { class: "small", style: { fontWeight: "600", margin: "4px 0 6px" }, text: "Where they played (attacking left to right)" }),
      pitch.root,
      el("div", { class: "heat-legend" }, "Less time",
        el("span", { class: "ramp", style: { background: `linear-gradient(90deg, color-mix(in srgb, ${teamColor(p.team)} 10%, transparent), ${teamColor(p.team)})` } }), "More time"),
      el("div", { class: "small", style: { fontWeight: "600", margin: "16px 0 8px" }, text: "Distance by speed zone (km/h)" }),
      el("div", { style: { display: "grid", gap: "6px" } }, ...zoneRows),
    );
  };

  $$("#player-team button").forEach((b) => {
    b.onclick = () => {
      teamFilter = b.dataset.team;
      $$("#player-team button").forEach((o) => o.setAttribute("aria-pressed", String(o === b)));
      const visible = game.stats.players.filter((p) => teamFilter === "all" || p.team === teamFilter);
      if (!visible.some((p) => p.player_id === selected)) {
        selected = visible.sort((a, b2) => b2.distance_m - a.distance_m)[0].player_id;
        drawDetail();
      }
      drawTable();
    };
  });
  // the search box selects a player: window.dispatchEvent(new CustomEvent("players:select", {detail: id}))
  window.removeEventListener("players:select", onSelect);
  onSelect = (e) => {
    const p = game.stats.players.find((x) => x.player_id === e.detail);
    if (!p) return;
    if (teamFilter !== "all" && p.team !== teamFilter) $("#player-team [data-team='all']").click();
    selected = p.player_id;
    drawTable();
    drawDetail();
    $("#player-table [aria-selected='true']")?.scrollIntoView({ block: "nearest" });
  };
  window.addEventListener("players:select", onSelect);
  drawTable();
  drawDetail();
}

let onSelect = () => {};
