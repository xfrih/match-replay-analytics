// Entry point: game selector, loading, view routing (one view per tab, by URL hash), the search box,
// the share link and the shortcuts dialog.

import { loadIndex, loadGame } from "./data.js";
import { Replay } from "./replay.js";
import { $, $$, el, setTeams, TEAM_NAME, fmt } from "./util.js";
import { renderSource, renderHeader, renderInsights, renderFlow, renderShape, renderNetworks, renderShots, renderPlayers, playerLabel } from "./views.js";
import { renderOverview, updateOverview } from "./overview.js";

const VIEWS = [
  { id: "replay", label: "Replay", hint: "Match video and the 2D replay", words: "video highlights pitch tracking watch" },
  { id: "overview", label: "Overview", hint: "Momentum, team stats, key events", words: "momentum stats timeline possession shots corners" },
  { id: "findings", label: "Findings", hint: "Generated insights", words: "insights summary story" },
  { id: "flow", label: "Match flow", hint: "Five-minute windows", words: "possession distance hsr compactness defensive line passes chart" },
  { id: "shape", label: "Team shape", hint: "Average positions in and out of possession", words: "formation hull width depth lineup" },
  { id: "network", label: "Passing", hint: "Passing networks", words: "pass network links nodes" },
  { id: "shots", label: "Shots", hint: "Shot map", words: "shot map goals" },
  { id: "players", label: "Players", hint: "Physical and on-ball table", words: "sprints distance speed heatmap table" },
  { id: "method", label: "Method", hint: "How each number is produced", words: "methodology limitations definitions ppda data" },
];
const VIEW_IDS = new Set(VIEWS.map((v) => v.id));

let replay = null;
let game = null;
let entryId = null;
let loadToken = 0;
let view = "replay";

// ------------------------------------------------------------------ loading
async function open(entry) {
  const token = ++loadToken;
  const loading = $("#loading");
  loading.hidden = false;
  $("#loading-text").textContent = `Loading ${entry.label}…`;
  $("#loading-bar").style.width = "0%";
  document.body.style.cursor = "progress";
  try {
    const g = await loadGame(entry, (p) => { $("#loading-bar").style.width = `${Math.round(p * 100)}%`; });
    if (token !== loadToken) return; // a newer selection won
    replay?.destroy();
    replay = null;
    game = g;
    entryId = entry.id;
    setTeams(g.meta);
    renderSource(g);
    renderHeader(g);
    renderOverview(g);
    renderInsights(g);
    renderFlow(g);
    renderShape(g);
    renderNetworks(g);
    renderShots(g);
    renderPlayers(g);
    replay = new Replay(g);
    const t = Number(new URLSearchParams(location.search).get("t"));
    if (new URLSearchParams(location.search).has("t") && Number.isFinite(t) && t >= 0 && t < g.n) {
      replay.video?.prefer(t);
      replay.seek(t);
    }
    updateOverview(Math.floor(replay.t));
    buildSearchIndex();
    loading.hidden = true;
  } catch (err) {
    console.error(err);
    $("#loading-text").textContent = `Could not load the match data (${err.message}). If you opened the file directly, serve the folder over HTTP: python -m match_analytics serve`;
  } finally {
    document.body.style.cursor = "";
  }
}

// ------------------------------------------------------------------ views
function viewFromHash() {
  const id = location.hash.slice(1);
  return VIEW_IDS.has(id) ? id : "replay";
}

/** Keep the tab strip in view when the view changes below a scrolled page. */
function scrollToTabs() {
  const tabs = $(".tabs");
  const top = tabs.getBoundingClientRect().top + window.scrollY - $(".topbar").offsetHeight - 8;
  if (window.scrollY > top) window.scrollTo({ top, behavior: "instant" });
}

function show(id) {
  const changed = id !== view;
  if (changed && view === "replay" && replay?.playing) replay.toggle(); // no video playing out of sight
  view = id;
  for (const s of $$("[data-view]")) s.hidden = s.dataset.view !== id;
  for (const a of $$("[data-view-link]")) {
    if (a.dataset.viewLink === id && !a.classList.contains("rail-logo") && !a.classList.contains("brand")) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  const tab = $(`.tabs a[data-view-link="${id}"]`);
  const strip = tab.parentElement, l = tab.offsetLeft - strip.offsetLeft, r = l + tab.offsetWidth;
  if (l < strip.scrollLeft || r > strip.scrollLeft + strip.clientWidth) strip.scrollTo({ left: Math.max(0, l - 24), behavior: "smooth" });
  // canvases laid out while hidden have no size: let them measure again
  if (id === "replay") window.dispatchEvent(new Event("resize"));
  if (changed) scrollToTabs();
}

function go(id) {
  if (location.hash.slice(1) !== id) location.hash = id; // the hashchange handler calls show()
  else show(id);
}

// ------------------------------------------------------------------ search
let index = [];
let results = [];
let active = -1;

function buildSearchIndex() {
  index = VIEWS.map((v) => ({ type: "View", label: v.label, meta: v.hint, words: v.words, run: () => go(v.id) }));
  const video = replay?.video;
  for (const c of video?.clips || []) {
    const L = video._clipLabel(c);
    index.push({ type: "Highlight", label: `${L.title} · ${L.who}`, meta: `${L.clock.label} · ${L.clock.half}${L.score ? ` · ${L.score}` : ""}`,
      words: `video clip ${c.kind}`, run: () => { go("replay"); video.selectClip(c, true); if (!replay.playing) replay.toggle(); } });
  }
  for (const e of game.stats.key_events) {
    let label, meta = "";
    const p = e.team && e.player != null ? game.player(e.team, e.player) : null;
    const who = p ? playerLabel(p) : e.player != null ? `#${e.player}` : "";
    if (e.kind === "goal") {
      label = `${e.clock} Goal · ${who}`;
      meta = `${TEAM_NAME[e.team]}${e.score ? ` · ${e.score.home}–${e.score.away}` : ""}`;
    } else if (e.kind === "substitution") {
      const off = e.player_off != null ? game.player(e.team, e.player_off) : null;
      label = `${e.clock} Substitution · ${who} on`;
      meta = `${TEAM_NAME[e.team]}${off ? ` · ${playerLabel(off)} off` : ""}`;
    } else if (e.kind === "half_time" || e.kind === "full_time") {
      label = `${e.clock} ${e.kind === "half_time" ? "Half time" : "Full time"}`;
      meta = e.score ? `${e.score.home}–${e.score.away}` : "";
    } else if (e.kind === "kick_off") {
      label = `${e.clock} Kick-off`;
      meta = e.period === 1 ? "1st half" : "2nd half";
    } else continue;
    index.push({ type: "Event", label, meta, words: `${e.kind.replace("_", " ")} event`,
      run: () => window.dispatchEvent(new CustomEvent("replay:seek", { detail: e.sample })) });
  }
  for (const p of game.stats.players) {
    index.push({ type: "Player", label: `${playerLabel(p)} · ${TEAM_NAME[p.team]}`,
      meta: `${fmt.int(p.minutes)} min · ${fmt.km(p.distance_m)} km · top ${fmt.dec1(p.top_speed_kmh)} km/h`,
      words: `player ${p.jersey} ${p.position || ""} ${p.is_gk ? "goalkeeper" : ""}`,
      run: () => { go("players"); window.dispatchEvent(new CustomEvent("players:select", { detail: p.player_id })); } });
  }
  for (const it of index) it.hay = `${it.type} ${it.label} ${it.meta} ${it.words}`.toLowerCase();
}

function search(q) {
  const terms = q.toLowerCase().split(/\s+/).filter(Boolean);
  if (!terms.length) return index.filter((it) => it.type === "View" || (it.type === "Highlight" && it.words.includes("goal"))).slice(0, 12);
  const hits = index.filter((it) => terms.every((t) => it.hay.includes(t)));
  const lead = terms[0];
  const rank = (it) => (it.label.toLowerCase().startsWith(lead) || it.label.toLowerCase().includes(`#${lead}`) ? 0 : 1);
  return hits.sort((a, b) => rank(a) - rank(b)).slice(0, 12);
}

function renderResults() {
  const box = $("#search-results");
  const input = $("#search");
  box.replaceChildren(...(results.length ? results.map((it, i) => {
    const row = el("div", { class: "sr-item", role: "option", id: `sr-${i}`, "aria-selected": String(i === active) },
      el("span", { class: "sr-type", text: it.type }),
      el("span", { class: "sr-text" }, el("b", { text: it.label }), el("span", { text: it.meta })));
    row.addEventListener("mousedown", (e) => { e.preventDefault(); choose(i); });
    row.addEventListener("mousemove", () => { if (active !== i) { active = i; markActive(); } });
    return row;
  }) : [el("div", { class: "sr-empty", text: "No matches. Try a shirt number, “goal” or a view name." })]));
  box.hidden = false;
  input.setAttribute("aria-expanded", "true");
  markActive();
}

function markActive() {
  const input = $("#search");
  $$("#search-results .sr-item").forEach((row, i) => row.setAttribute("aria-selected", String(i === active)));
  if (active >= 0) {
    input.setAttribute("aria-activedescendant", `sr-${active}`);
    $(`#sr-${active}`)?.scrollIntoView({ block: "nearest" });
  } else input.removeAttribute("aria-activedescendant");
}

function closeResults() {
  $("#search-results").hidden = true;
  $("#search").setAttribute("aria-expanded", "false");
  $("#search").removeAttribute("aria-activedescendant");
  active = -1;
}

function choose(i) {
  const it = results[i];
  if (!it) return;
  const input = $("#search");
  input.value = "";
  closeResults();
  input.blur();
  it.run();
}

function bindSearch() {
  const input = $("#search");
  const refresh = () => { results = search(input.value); active = results.length ? 0 : -1; renderResults(); };
  input.addEventListener("input", refresh);
  input.addEventListener("focus", refresh);
  input.addEventListener("blur", closeResults);
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!results.length) return;
      active = (active + (e.key === "ArrowDown" ? 1 : -1) + results.length) % results.length;
      markActive();
    } else if (e.key === "Enter") {
      e.preventDefault();
      choose(Math.max(0, active));
    } else if (e.key === "Escape") {
      input.value = "";
      input.blur();
    }
  });
}

// ------------------------------------------------------------------ share, dialog, keys
let toastTimer = 0;
function toast(text) {
  const t = $("#toast");
  t.textContent = text;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, 2400);
}

async function share() {
  if (!replay) return;
  const params = new URLSearchParams(location.search);
  params.set("game", entryId);
  params.set("t", String(Math.round(replay.t)));
  const url = `${location.origin}${location.pathname}?${params}#replay`;
  history.replaceState(null, "", url);
  const clock = game.clock(Math.round(replay.t));
  try {
    await navigator.clipboard.writeText(url);
    toast(`Link to ${clock.label} (${clock.half}) copied`);
  } catch {
    toast("Copy the link from the address bar");
  }
}

function bindChrome() {
  const dialog = $("#shortcuts");
  for (const b of $$("[data-open-shortcuts]")) b.addEventListener("click", () => dialog.showModal());
  for (const b of $$("[data-close-dialog]")) b.addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (e) => {
    const r = dialog.getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) dialog.close();
  });
  $("#share").addEventListener("click", share);
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && (e.key === "k" || e.key === "K")) {
      e.preventDefault();
      $("#search").focus();
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest("input, select, textarea") || dialog.open) return;
    if (e.key === "/") { e.preventDefault(); $("#search").focus(); }
    else if (e.key === "?") { e.preventDefault(); dialog.showModal(); }
  });
}

// ------------------------------------------------------------------ start
async function init() {
  window.addEventListener("replay:seek", (e) => {
    go("replay");
    replay?.playFrom(e.detail);
  });
  window.addEventListener("replay:time", (e) => updateOverview(e.detail));
  window.addEventListener("hashchange", () => show(viewFromHash()));
  show(viewFromHash());
  bindSearch();
  bindChrome();

  let games;
  try {
    games = await loadIndex();
  } catch {
    $("#loading-text").textContent = "No exported data found. Run `python -m match_analytics build` first, then serve the web folder over HTTP.";
    return;
  }
  const select = $("#game-select");
  select.replaceChildren(...games.map((g, i) => {
    const o = document.createElement("option");
    o.value = String(i);
    o.textContent = `${g.short_label || g.label} · ${g.score.home}–${g.score.away}`;
    return o;
  }));
  const fromUrl = games.findIndex((g) => g.id === new URLSearchParams(location.search).get("game"));
  select.value = String(Math.max(0, fromUrl));
  select.hidden = games.length < 2; // one match: the header already names it
  select.addEventListener("change", () => {
    const g = games[Number(select.value)];
    history.replaceState(null, "", `?game=${encodeURIComponent(g.id)}${location.hash}`);
    open(g);
  });
  open(games[Number(select.value)]);
}

init();
