// Match overview in the style of a live-score app: attack momentum per minute, the headline
// stats card and the key-event timeline. Clicking a bar or an event plays that moment.

import { $, el, svg, fmt, TEAM_NAME, isMissing, showTooltip, hideTooltip } from "./util.js";
import { dataTable } from "./charts.js";
import { icon, ICON_LABEL } from "./icons.js";
import { playerLabel } from "./views.js";

const LEAD_IN_S = 6; // a timeline click starts the replay this long before the event
const ICON_PX = 20;
const MARK_KINDS = ["goal", "own_goal", "red_card", "yellow_card", "substitution"];

const seekTo = (sample) => window.dispatchEvent(new CustomEvent("replay:seek", { detail: Math.max(0, Math.round(sample)) }));

/** "24'", "45+1'", "90+2'" for minute index m (0-based) of period p. */
function minuteLabel(p, m) {
  const base = p === 1 ? 0 : 45, cap = p === 1 ? 45 : 90;
  const minute = base + m + 1;
  return minute > cap ? `${cap}+${minute - cap}'` : `${minute}'`;
}

const who = (game, team, jersey) => {
  if (jersey == null) return TEAM_NAME[team];
  const p = game.player(team, jersey);
  return p ? playerLabel(p) : `#${jersey}`;
};

const scoreText = (s) => (s ? `${s.home}-${s.away}` : "");

// ------------------------------------------------------------------ momentum
let momentum = null;

export function renderMomentum(game) {
  momentum?.observer.disconnect();
  const host = $("#momentum-chart");
  const toggle = $('[data-table-for="momentum-chart"]');
  const rows = game.stats.momentum;
  const periods = game.meta.periods;
  const perPeriod = Object.fromEntries(periods.map((p) => [p.period, rows.filter((r) => r.period === p.period)]));
  const n1 = perPeriod[1]?.length || 0;
  const GAP = 3;
  const slotOf = (period, m) => (period === 1 ? m : n1 + GAP + m);
  const nSlots = n1 + GAP + (perPeriod[2]?.length || 0);
  const indexIn = (r) => r.minute - (r.period === 1 ? 0 : 45);

  // Event icons: home above the bars, away below; same kind in the same minute merges (×n).
  const merged = new Map();
  for (const e of game.stats.key_events) {
    if (!MARK_KINDS.includes(e.kind) || !e.team) continue;
    const list = perPeriod[e.period] || [];
    const m = Math.max(0, Math.min(list.length - 1, Math.floor(e.minute - (e.period === 1 ? 0 : 45))));
    const key = `${e.team}|${e.kind}|${e.period}|${m}`;
    if (!merged.has(key)) merged.set(key, { ...e, slot: slotOf(e.period, m), count: 0, items: [] });
    const g = merged.get(key);
    g.count++;
    g.items.push(e);
  }
  const marks = [...merged.values()].sort((a, b) => a.slot - b.slot || MARK_KINDS.indexOf(a.kind) - MARK_KINDS.indexOf(b.kind));

  const home = game.stats.momentum.filter((r) => r.net > 0).length;
  const away = game.stats.momentum.filter((r) => r.net < 0).length;
  $("#momentum-note").textContent = `Seconds per minute with the ball in the attacking third (a second in the box counts twice), `
    + `${TEAM_NAME.home} minus ${TEAM_NAME.away}. ${TEAM_NAME.home} were on top in ${home} minutes and `
    + `${TEAM_NAME.away} in ${away}.`;

  const draw = () => {
    if (toggle.getAttribute("aria-pressed") === "true") {
      host.dataset.tableView = "1";
      host.replaceChildren(el("div", { class: "table-scroll" },
        dataTable(["Minute", `${TEAM_NAME.home} (s)`, `${TEAM_NAME.away} (s)`, "Net"],
          rows.map((r) => [minuteLabel(r.period, indexIn(r)), fmt.dec1(r.home), fmt.dec1(r.away), fmt.dec1(r.net)]))));
      return;
    }
    delete host.dataset.tableView;
    const width = Math.max(300, host.clientWidth);
    const compact = width < 560;
    const left = 4, right = 4;
    const slotW = (width - left - right) / nSlots;
    const xOf = (slot) => left + slot * slotW;

    // greedy levels so icons in neighbouring minutes do not overlap
    const levels = { home: [], away: [] };
    for (const mk of marks) {
      const cx = xOf(mk.slot + 0.5);
      const lv = levels[mk.team];
      let level = lv.findIndex((last) => cx - last >= ICON_PX + 2);
      if (level < 0) level = lv.length < 3 ? lv.length : lv.length - 1;
      lv[level] = cx;
      mk.level = level;
      mk.cx = cx;
    }
    const rowsUp = Math.max(1, levels.home.length), rowsDown = Math.max(1, levels.away.length);
    const iconBand = (r) => r * (ICON_PX + 3) + 4;
    const plotH = compact ? 140 : 210;
    const top = iconBand(rowsUp), mid = top + plotH / 2, bottom = top + plotH;
    const height = bottom + iconBand(rowsDown) + 20;
    const maxAbs = Math.max(10, ...rows.map((r) => Math.abs(r.net)));
    const yOf = (v) => mid - (v / maxAbs) * (plotH / 2 - 2);

    const root = svg("svg", { viewBox: `0 0 ${width} ${height}`, width, height, role: "img",
      "aria-label": `Attack momentum by minute. ${$("#momentum-note").textContent}` });
    root.append(svg("rect", { class: "band", x: left, y: top, width: width - left - right, height: plotH / 2, fill: "var(--home)" }));
    root.append(svg("rect", { class: "band", x: left, y: mid, width: width - left - right, height: plotH / 2, fill: "var(--away)" }));
    root.append(svg("line", { class: "axis", x1: left, x2: width - right, y1: mid, y2: mid }));

    const gapPx = slotW > 5 ? 2 : 1;
    const bw = Math.max(1, slotW - gapPx);
    for (const r of rows) {
      if (!r.net) continue;
      const x = xOf(slotOf(r.period, indexIn(r))) + gapPx / 2;
      const y1 = yOf(r.net), rad = Math.min(4, bw / 2, Math.abs(y1 - mid));
      const up = r.net > 0, y0 = mid;
      const d = up
        ? `M${x},${y0} V${y1 + rad} Q${x},${y1} ${x + rad},${y1} H${x + bw - rad} Q${x + bw},${y1} ${x + bw},${y1 + rad} V${y0} Z`
        : `M${x},${y0} V${y1 - rad} Q${x},${y1} ${x + rad},${y1} H${x + bw - rad} Q${x + bw},${y1} ${x + bw},${y1 - rad} V${y0} Z`;
      root.append(svg("path", { d, fill: up ? "var(--home)" : "var(--away)" }));
    }

    // minute ticks and the half-time gap
    const ticks = [[1, 0, "0'"], [1, 15, "15'"], [1, 30, "30'"], [2, 0, "45'"], [2, 15, "60'"], [2, 30, "75'"], [2, 45, "90'"]];
    for (const [p, m, label] of ticks) {
      if (m >= (perPeriod[p]?.length || 0)) continue;
      const x = xOf(slotOf(p, m));
      root.append(svg("text", { x, y: height - 4, "text-anchor": p === 1 && m === 0 ? "start" : "middle", text: label }));
    }
    root.append(svg("text", { class: "ht", x: xOf(n1 + GAP / 2), y: mid + 4, "text-anchor": "middle", text: "HT" }));

    // event icons
    for (const mk of marks) {
      const up = mk.team === "home";
      const cy = up ? top - iconBand(mk.level) + ICON_PX / 2 + 1 : bottom + iconBand(mk.level) - ICON_PX / 2 - 1;
      const g = svg("g", { class: "mark", transform: `translate(${mk.cx - ICON_PX / 2},${cy - ICON_PX / 2})`, tabindex: "0", role: "button",
        "aria-label": `${ICON_LABEL[mk.kind]}, ${TEAM_NAME[mk.team]}, ${mk.clock}` });
      const ic = icon(mk.kind);
      ic.setAttribute("width", ICON_PX); ic.setAttribute("height", ICON_PX);
      g.append(ic);
      if (mk.count > 1) g.append(svg("text", { x: ICON_PX + 1, y: ICON_PX - 3, class: "count", text: `×${mk.count}` }));
      const tip = (x, y) => showTooltip(x, y, `${mk.clock} · ${ICON_LABEL[mk.kind]}`, mk.items.map((e) => ({
        color: `var(--${e.team})`,
        value: who(game, e.team, e.player),
        label: e.kind === "substitution" ? `on, ${who(game, e.team, e.player_off)} off` : e.kind === "goal" ? scoreText(e.score) : "",
      })));
      g.addEventListener("pointermove", (ev) => tip(ev.clientX, ev.clientY));
      g.addEventListener("pointerleave", hideTooltip);
      g.addEventListener("focus", () => { const b = g.getBoundingClientRect(); tip(b.right, b.top); });
      g.addEventListener("blur", hideTooltip);
      const go = () => seekTo(mk.items[0].sample - LEAD_IN_S * game.fps);
      g.addEventListener("click", go);
      g.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); go(); } });
      g.style.cursor = "pointer";
      root.append(g);
    }

    // hover + click layer, one target per minute (taller than the bars)
    const now = svg("line", { class: "now", x1: 0, x2: 0, y1: top - 2, y2: bottom + 2, visibility: "hidden" });
    root.append(now);
    for (const r of rows) {
      const slot = slotOf(r.period, indexIn(r));
      const hit = svg("rect", { class: "bar", x: xOf(slot), y: top, width: slotW, height: plotH, fill: "transparent" });
      const label = minuteLabel(r.period, indexIn(r));
      hit.addEventListener("pointermove", (ev) => showTooltip(ev.clientX, ev.clientY, `${label} · click to watch`, [
        { color: "var(--home)", value: `${fmt.dec1(r.home)} s`, label: TEAM_NAME.home },
        { color: "var(--away)", value: `${fmt.dec1(r.away)} s`, label: TEAM_NAME.away },
      ]));
      hit.addEventListener("pointerleave", hideTooltip);
      hit.addEventListener("click", () => {
        const p = periods.find((x) => x.period === r.period);
        seekTo(p.start + indexIn(r) * 60 * game.fps);
      });
      root.append(hit);
    }
    host.replaceChildren(root);
    momentum.now = now;
    momentum.xAt = (k) => {
      const p = game.periodAt(k);
      const m = (k - p.start) / game.fps / 60;
      const len = perPeriod[p.period]?.length || 0;
      return xOf(slotOf(p.period, Math.min(m, len)));
    };
    if (momentum.k != null) updateMomentum(momentum.k);
  };

  momentum = { draw, now: null, xAt: null, k: momentum?.k ?? null, observer: new ResizeObserver(() => { if (!host.dataset.tableView) draw(); }) };
  toggle.onclick = () => {
    toggle.setAttribute("aria-pressed", String(toggle.getAttribute("aria-pressed") !== "true"));
    toggle.textContent = toggle.getAttribute("aria-pressed") === "true" ? "Chart view" : "Table view";
    draw();
  };
  draw();
  momentum.observer.observe(host);
}

function updateMomentum(k) {
  if (!momentum?.now || !momentum.xAt) return;
  const x = momentum.xAt(k);
  momentum.now.setAttribute("x1", x);
  momentum.now.setAttribute("x2", x);
  momentum.now.setAttribute("visibility", "visible");
}

// ------------------------------------------------------------------ stats card
/** One comparison row: both values, the label, and a bar per team scaled to their sum. */
function statLine(name, h, a, f, { lower = false, note = null } = {}) {
  const ok = h != null && a != null && !Number.isNaN(h) && !Number.isNaN(a);
  const lead = !ok || h === a ? null : (h > a) !== lower ? "home" : "away";
  const sum = ok ? Math.abs(h) + Math.abs(a) || 1 : 1;
  const node = el("div", { class: "stat-line" },
    el("div", { class: "top" },
      el("b", { class: lead === "home" ? "lead home" : "", text: f(h) }),
      el("span", { class: "name", text: name }),
      el("b", { class: lead === "away" ? "lead away" : "", text: f(a) })),
    el("div", { class: "bars", "aria-hidden": "true" },
      el("span", { class: "h" }, el("i", { style: { width: `${ok ? (Math.abs(h) / sum) * 100 : 0}%` } })),
      el("span", { class: "a" }, el("i", { style: { width: `${ok ? (Math.abs(a) / sum) * 100 : 0}%` } }))));
  if (note) node.append(el("div", { class: "note", text: note }));
  return node;
}

export function renderStats(game) {
  const t = game.stats.team, H = t.home, A = t.away;
  const noTarget = isMissing(game, "shots_on_target");
  const has = (metric) => !isMissing(game, metric);
  const group = (title, ...lines) => el("div", { class: "stat-group" }, el("h4", { text: title }), ...lines.filter(Boolean));

  $("#stats-card").replaceChildren(
    el("div", { class: "stats-teams" },
      el("span", { class: "home" }, el("span", { class: "key home" }), TEAM_NAME.home),
      el("span", { class: "away" }, el("span", { class: "key away" }), TEAM_NAME.away)),
    group("Ball and attacks",
      statLine("Possession", H.possession, A.possession, fmt.pct),
      statLine("Attacks", H.attacks, A.attacks, fmt.int),
      statLine("Dangerous attacks", H.dangerous_attacks, A.dangerous_attacks, fmt.int)),
    group("Shooting and set pieces",
      statLine("Shots", H.shots, A.shots, fmt.int),
      noTarget ? null : statLine("Shots on target", H.shots_on_target, A.shots_on_target, fmt.int),
      statLine("Corners", H.corners, A.corners, fmt.int),
      has("yellow_cards") ? statLine("Yellow cards", H.yellow_cards, A.yellow_cards, fmt.int, { lower: true }) : null,
      has("red_cards") ? statLine("Red cards", H.red_cards, A.red_cards, fmt.int, { lower: true }) : null),
    group("Passing",
      statLine("Passes completed", H.passes, A.passes, fmt.int),
      statLine("Pass accuracy", H.pass_accuracy, A.pass_accuracy, fmt.pct),
      statLine("Progressive passes", H.progressive_passes, A.progressive_passes, fmt.int),
      statLine("Final-third entries", H.final_third_entries, A.final_third_entries, fmt.int)),
    group("Without the ball",
      statLine("Recoveries", H.recoveries, A.recoveries, fmt.int),
      statLine("PPDA", H.ppda, A.ppda, fmt.dec1, { lower: true, note: "passes allowed per defensive action: lower = more intense press" })),
    group("Running",
      statLine("Distance (km)", H.distance_km, A.distance_km, fmt.dec1),
      statLine("High-speed running (km)", H.hsr_km, A.hsr_km, fmt.dec1),
      statLine("Sprints", H.sprints, A.sprints, fmt.int),
      statLine("Substitutions", H.substitutions, A.substitutions, fmt.int, { note: "read from the tracking; re-entries count" })),
    el("p", { class: "stats-note", text: noTarget
      ? "Shots on target and cards are not labelled in this source. Corners are inferred from the labels."
      : "Corners, yellow cards and red cards from the event log." }),
  );
}

// ------------------------------------------------------------------ timeline
let timelineRows = [];

const KIND_TEXT = { goal: "Goal", own_goal: "Own goal", yellow_card: "Yellow card", red_card: "Red card", substitution: "Substitution" };

export function renderTimeline(game) {
  const list = $("#timeline");
  const items = [];
  timelineRows = [];
  const events = game.stats.key_events.slice().sort((a, b) => b.frame - a.frame || (b.kind === "full_time") - (a.kind === "full_time"));
  // a team's substitutions in the same minute share one row (16 of them come at half-time)
  const entries = [], subGroups = new Map();
  for (const e of events) {
    if (e.kind !== "substitution") { entries.push(e); continue; }
    const key = `${e.team}|${e.clock}`;
    if (!subGroups.has(key)) { const g = { kind: "sub_group", team: e.team, clock: e.clock, subs: [] }; subGroups.set(key, g); entries.push(g); }
    subGroups.get(key).subs.push(e);
  }
  for (const entry of entries) {
    const e = entry.kind === "sub_group" && entry.subs.length === 1 ? entry.subs[0] : entry;
    let node, sample, lead = LEAD_IN_S * game.fps;
    if (e.kind === "kick_off" || e.kind === "full_time" || e.kind === "half_time") {
      const text = e.kind === "kick_off" ? (e.period === 1 ? "Kick-off" : "Second half") : `${e.kind === "half_time" ? "HT" : "FT"} ${scoreText(e.score)}`;
      if (e.kind === "kick_off" && e.period !== 1) continue; // the HT marker already splits the halves
      node = el("li", { class: "tl-marker", tabindex: "0", "aria-label": `${text}, ${e.clock}` },
        e.kind === "half_time" ? null : icon("whistle", { bg: false }), el("span", { text }));
      sample = e.sample;
      if (e.kind === "kick_off") lead = 0;
    } else if (e.kind === "sub_group") {
      const side = e.team;
      const pairs = e.subs.map((s) => `${who(game, side, s.player)} for ${who(game, side, s.player_off)}`);
      sample = Math.min(...e.subs.map((s) => s.sample));
      const item = el("div", { class: `tl-item ${side}` },
        icon("substitution"),
        el("div", { class: "who" }, el("b", { text: `${e.subs.length} substitutions` }), el("span", { text: pairs.join(" · ") })));
      node = el("li", { class: "tl-row tl-group", tabindex: "0", "aria-label": `${e.clock} ${e.subs.length} substitutions, ${TEAM_NAME[side]}: ${pairs.join(", ")}` },
        item, el("span", { class: "min", text: e.clock }));
      node.title = `${pairs.join("\n")}\nWatch this moment`;
    } else {
      const side = e.team || "home";
      const sub = e.kind === "substitution";
      const main = who(game, side, e.player);
      const detail = sub ? `${who(game, side, e.player_off)} off` : KIND_TEXT[e.kind] || e.kind;
      const item = el("div", { class: `tl-item ${side}` },
        icon(e.kind === "own_goal" ? "own_goal" : e.kind),
        el("div", { class: "who" }, el("b", { text: sub ? `${main} on` : main }), el("span", { text: detail })),
        e.kind === "goal" || e.kind === "own_goal" ? el("span", { class: "badge", text: scoreText(e.score) }) : null);
      node = el("li", { class: `tl-row kind-${e.kind}`, tabindex: "0", "aria-label": `${e.clock} ${KIND_TEXT[e.kind] || e.kind}, ${TEAM_NAME[side]}, ${main}${sub ? `, ${detail}` : ""}` },
        item, el("span", { class: "min", text: e.clock }));
      sample = e.sample;
    }
    const go = () => seekTo(sample - lead);
    node.addEventListener("click", go);
    node.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); go(); } });
    if (!node.title) node.title = "Watch this moment";
    timelineRows.push([node, sample]);
    items.push(node);
  }
  list.replaceChildren(...items);

  const kinds = ["goal", "substitution", "yellow_card", "red_card"];
  const legend = kinds.map((k) => el("span", {}, icon(k), ICON_LABEL[k]));
  legend.push(el("span", {}, icon("whistle"), "Kick-off / full time"));
  if (isMissing(game, "yellow_cards")) legend.push(el("span", { class: "small", text: "Cards are not labelled in this source." }));
  $("#timeline-legend").replaceChildren(...legend);
}

/** Highlight the latest event at or before sample k (rows are newest first). */
function updateTimeline(k) {
  const latest = timelineRows.find(([, sample]) => sample <= k)?.[0];
  for (const [node] of timelineRows) node.classList.toggle("now", node === latest);
}

/** Follow the replay: the momentum marker and which events have happened yet. */
export function updateOverview(k) {
  if (momentum) momentum.k = k;
  updateMomentum(k);
  updateTimeline(k);
}

export function renderOverview(game) {
  renderMomentum(game);
  renderStats(game);
  renderTimeline(game);
}
