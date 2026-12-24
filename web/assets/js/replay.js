// The canvas replay: playback loop, overlays, picking, live side panel. When the game has video
// (video.js), the video is the clock while it plays and the replay follows the frame on screen.

import { CanvasPitch } from "./pitch.js";
import { $, el, fmt, themeColors, withAlpha, convexHull, TEAM_NAME } from "./util.js";
import { playerLabel } from "./views.js";
import { VideoStage } from "./video.js";

const TRAIL_SAMPLES = 12; // 2.4 s at 5 Hz
const SPEEDS = [1, 2, 4, 8, 16];
const FONT = "Geist, system-ui, sans-serif";
const EVENT_LABEL = {
  "SET PIECE": "set piece", RECOVERY: "recovery", "BALL LOST": "lost the ball", "BALL OUT": "Ball out",
  "FAULT RECEIVED": "was fouled", CARD: "card", CHALLENGE: "duel",
  CARRY: "carried the ball", HEADER: "header", BLOCK: "block",
};

function describe(ev) {
  const who = ev.from != null ? `#${ev.from}` : "";
  const sub = (ev.sub || "").toLowerCase();
  switch (ev.type) {
    case "PASS": return `${who} → #${ev.to ?? "?"}${sub ? ` · ${sub}` : ""}`;
    case "RECOVERY": return `${who} ${sub && sub !== "saved" ? sub : "recovery"}`;
    case "SHOT": return isGoal(ev) ? `GOAL ${who}` : `${who} shot · ${sub.replace(/-/g, ", ")}`;
    case "SET PIECE": return `${sub || "set piece"} ${who}`.trim();
    case "BALL OUT": return "Ball out";
    case "CARD": return `${sub} card ${who}`;
    case "BALL LOST": return `${who} lost the ball${sub ? ` (${sub.replace(/-/g, ", ")})` : ""}`;
    default: return `${who} ${EVENT_LABEL[ev.type] || ev.type.toLowerCase()}`;
  }
}

const isGoal = (ev) => ev.type === "SHOT" && /GOAL$|-GOAL/.test(ev.sub);

export class Replay {
  constructor(game) {
    this.game = game;
    this.canvas = $("#pitch");
    this.pitch = new CanvasPitch(this.canvas);
    this.t = game.meta.periods[0].start;
    this.speed = 1;
    this.playing = false;
    this.selected = null;
    this.lastK = -1;
    this.options = {};
    this._bindControls();
    this.refreshColors();
    this._buildMarkers();
    this._onResize = () => { this.pitch.resize(); this.pitch.renderBackground(this.colors); this.draw(); };
    window.addEventListener("resize", this._onResize);
    this._loop = this._loop.bind(this);
    this.video = game.video ? new VideoStage(game, this) : null;
    if (this.video?.clips.length) this.video.selectClip(this.video.clips[0], true);
    this.draw();
    this._updatePanel(true);
  }

  destroy() {
    this.playing = false;
    this.video?.destroy();
    window.removeEventListener("resize", this._onResize);
    this._abort.abort();
  }

  refreshColors() {
    this.colors = themeColors();
    this.pitch.renderBackground(this.colors);
    this.draw();
  }

  // ---------------------------------------------------------------- controls
  _bindControls() {
    this._abort = new AbortController();
    const sig = { signal: this._abort.signal };
    const seek = $("#seek");
    seek.max = String(this.game.n - 1);
    seek.addEventListener("input", () => { this.seek(Number(seek.value)); }, sig);
    $("#play").addEventListener("click", () => this.toggle(), sig);
    $("#back").addEventListener("click", () => this.seek(this.t - 10 * this.game.fps), sig);
    $("#fwd").addEventListener("click", () => this.seek(this.t + 10 * this.game.fps), sig);
    const speed = $("#speed");
    const setSpeed = (v) => {
      this.speed = v;
      speed.textContent = `${v}×`;
      speed.setAttribute("aria-label", `Playback speed ${v}×`);
      if (this.playing) this.video?.sync(this.t, true, this.speed);
    };
    setSpeed(1);
    speed.addEventListener("click", () => setSpeed(SPEEDS[(SPEEDS.indexOf(this.speed) + 1) % SPEEDS.length]), sig);
    const opts = ["trails", "shape", "lines", "events", "speed", "numbers"];
    for (const o of opts) {
      const input = $(`#opt-${o}`);
      this.options[o] = input.checked;
      input.addEventListener("change", () => { this.options[o] = input.checked; this.draw(); }, sig);
    }
    this.canvas.addEventListener("click", (e) => this._pick(e), sig);
    document.addEventListener("keydown", (e) => {
      if (e.target.closest("input, select, textarea") && e.target.id !== "seek") return;
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const replayVisible = this.canvas.getBoundingClientRect().bottom > 0;
      if (!replayVisible) return;
      if (e.code === "Space") { e.preventDefault(); this.toggle(); }
      else if (e.key === "[" || e.key === "]") this.video?.stepClip(e.key === "]" ? 1 : -1);
      else if (e.key === "f" || e.key === "F") this.video?.toggleFullscreen();
      else if (e.key === "ArrowRight") { e.preventDefault(); this.seek(this.t + 10 * this.game.fps); }
      else if (e.key === "ArrowLeft") { e.preventDefault(); this.seek(this.t - 10 * this.game.fps); }
      else if (e.key === ".") this.seek(Math.floor(this.t) + 1);
      else if (e.key === ",") this.seek(Math.ceil(this.t) - 1);
    }, sig);
  }

  _buildMarkers() {
    const box = $("#scrub-marks");
    box.replaceChildren();
    const n = this.game.n;
    for (const ev of this.game.events) {
      if (ev.type !== "SHOT") continue;
      const goal = isGoal(ev);
      box.append(el("div", {
        class: `scrub-mark${goal ? " goal" : ""}`,
        style: { left: `${(ev.s / (n - 1)) * 100}%`, background: goal ? "var(--text)" : "var(--text-3)" },
        title: `${TEAM_NAME[ev.team]} ${goal ? "goal" : "shot"} · ${this.game.clock(ev.s).label}`,
      }));
    }
    const ht = this.game.meta.periods[1]?.start;
    if (ht) box.append(el("div", { class: "scrub-ht", style: { left: `${(ht / (n - 1)) * 100}%` } }));
  }

  toggle() {
    this.playing = !this.playing;
    $("#play").classList.toggle("is-playing", this.playing);
    $("#play").setAttribute("aria-label", this.playing ? "Pause" : "Play");
    if (this.playing) {
      if (this.t >= this.game.n - 1) this.t = 0;
      if (this.video) this.video.blocked = false;
      this._last = performance.now();
      requestAnimationFrame(this._loop);
    }
    this.video?.sync(this.t, this.playing, this.speed);
  }

  seek(t) {
    this.t = Math.max(0, Math.min(this.game.n - 1, t));
    this.video?.sync(this.t, this.playing, this.speed, true);
    this.draw();
    this._updatePanel();
  }

  /** Jump to a sample (a chart or timeline click) and start playing. */
  playFrom(sample) {
    this.video?.prefer(sample);
    this.seek(sample);
    if (!this.playing) this.toggle();
  }

  _loop(now) {
    if (!this.playing) return;
    const dt = Math.min(0.1, (now - this._last) / 1000);
    this._last = now;
    let advance = true;
    if (this.video) {
      const r = this.video.sync(this.t, true, this.speed);
      if (r.driving && r.t != null) { this.t = Math.max(0, Math.min(this.game.n - 1, r.t)); advance = false; }
      else if (r.waiting) advance = false; // hold the replay while the video buffers
      if (r.ended) { this.toggle(); this.draw(); this._updatePanel(); return; } // end of a highlight
    }
    if (advance) this.t += dt * this.game.fps * this.speed;
    if (this.t >= this.game.n - 1) { this.t = this.game.n - 1; this.toggle(); }
    this.draw();
    this._updatePanel();
    requestAnimationFrame(this._loop);
  }

  // ---------------------------------------------------------------- picking
  _pick(e) {
    const r = this.canvas.getBoundingClientRect();
    const [mx, my] = this.pitch.toMetres((e.clientX - r.left) * this.pitch.dpr, (e.clientY - r.top) * this.pitch.dpr);
    const P = this.game.positionsAt(this.t);
    let best = null, bestD = 3.0;
    for (let i = 0; i < this.game.nPlayers; i++) {
      const x = P[i * 2], y = P[i * 2 + 1];
      if (Number.isNaN(x)) continue;
      const d = Math.hypot(x - mx, y - my);
      if (d < bestD) { bestD = d; best = i; }
    }
    this.selected = best === this.selected ? null : best;
    this.draw();
    this._updatePanel(true);
  }

  // ---------------------------------------------------------------- drawing
  draw() {
    const g = this.game, ctx = this.pitch.ctx, P = g.positionsAt(this.t), C = this.colors;
    const s = this.pitch.scale, k = Math.floor(this.t);
    const px = (x) => this.pitch.px(x), py = (y) => this.pitch.py(y);
    this.pitch.drawBackground();

    const teamCols = { home: [], away: [] };
    g.players.forEach((p, i) => { if (!Number.isNaN(P[i * 2])) teamCols[p.team].push(i); });

    // Team shape (outfield convex hull)
    if (this.options.shape) {
      for (const team of ["home", "away"]) {
        const pts = teamCols[team].filter((i) => !g.players[i].gk).map((i) => [P[i * 2], P[i * 2 + 1]]);
        if (pts.length < 3) continue;
        const hull = convexHull(pts);
        ctx.beginPath();
        hull.forEach(([x, y], j) => (j ? ctx.lineTo(px(x), py(y)) : ctx.moveTo(px(x), py(y))));
        ctx.closePath();
        ctx.fillStyle = withAlpha(C[team], 0.12);
        ctx.fill();
        ctx.strokeStyle = withAlpha(C[team], 0.7);
        ctx.lineWidth = 1.5 * this.pitch.dpr;
        ctx.stroke();
      }
    }

    // Defensive lines: mean x of the four deepest outfield players
    if (this.options.lines) {
      ctx.save();
      ctx.setLineDash([6 * this.pitch.dpr, 4 * this.pitch.dpr]);
      ctx.lineWidth = 1.5 * this.pitch.dpr;
      ctx.font = `${11 * this.pitch.dpr}px ${FONT}`;
      for (const team of ["home", "away"]) {
        const dir = g.direction(team, k);
        const xs = teamCols[team].filter((i) => !g.players[i].gk).map((i) => P[i * 2] * dir).sort((a, b) => a - b);
        if (xs.length < 4) continue;
        const line = (xs[0] + xs[1] + xs[2] + xs[3]) / 4;
        const x = px(line * dir);
        ctx.strokeStyle = withAlpha(C[team], 0.85);
        ctx.beginPath(); ctx.moveTo(x, py(34)); ctx.lineTo(x, py(-34)); ctx.stroke();
        ctx.fillStyle = C.text2;
        ctx.textAlign = dir > 0 ? "left" : "right";
        ctx.fillText(`${(line + 52.5).toFixed(0)} m`, x + (dir > 0 ? 4 : -4) * this.pitch.dpr, py(-34) - 4 * this.pitch.dpr);
      }
      ctx.restore();
    }

    // Comet trails: wide and opaque at the player, thin and faint 2.4 s back
    const R = Math.max(8 * this.pitch.dpr, 0.95 * s);
    if (this.options.trails) {
      ctx.lineCap = "round";
      for (let i = 0; i < g.nEntities; i++) {
        const isBall = i === g.ballIndex;
        const color = isBall ? C.ball : C[g.teamOf[i]];
        const w0 = isBall ? 0.5 * R : 1.1 * R;
        let prev = Number.isNaN(P[i * 2]) ? null : [P[i * 2], P[i * 2 + 1]];
        for (let j = 0; j < TRAIL_SAMPLES && prev; j++) {
          if (k - j < 0) break;
          const q = g.raw(k - j, i);
          if (!q) break;
          const f = 1 - j / TRAIL_SAMPLES;
          ctx.strokeStyle = withAlpha(color, (isBall ? 0.55 : 0.32) * f);
          ctx.lineWidth = Math.max(1, w0 * f);
          ctx.beginPath(); ctx.moveTo(px(prev[0]), py(prev[1])); ctx.lineTo(px(q[0]), py(q[1])); ctx.stroke();
          prev = q;
        }
      }
    }

    // Events: pass and shot arrows active around the current time
    if (this.options.events) {
      const last = g.lastEventIndex(k);
      for (let j = last; j >= 0 && j > last - 6; j--) {
        const ev = g.events[j];
        if (ev.type !== "PASS" && ev.type !== "SHOT") continue;
        if (k > ev.e + 4 || ev.sx == null || ev.ex == null) continue;
        const fade = k > ev.e ? 1 - (k - ev.e) / 5 : 1;
        this._arrow(ctx, px(ev.sx), py(ev.sy), px(ev.ex), py(ev.ey), withAlpha(ev.type === "SHOT" ? C.text : C[ev.team], 0.9 * fade), ev.type === "SHOT");
      }
    }

    // Players; a yellow ring marks the player on the ball
    const carrier = g.carrier(P, k);
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (let i = 0; i < g.nPlayers; i++) {
      const x = P[i * 2], y = P[i * 2 + 1];
      if (Number.isNaN(x)) continue;
      const p = g.players[i], X = px(x), Y = py(y);
      if (i === carrier) {
        ctx.beginPath(); ctx.arc(X, Y, R + 4 * this.pitch.dpr, 0, 2 * Math.PI);
        ctx.strokeStyle = C.accent; ctx.lineWidth = 2.5 * this.pitch.dpr; ctx.stroke();
      }
      if (i === this.selected) {
        ctx.beginPath(); ctx.arc(X, Y, R + 6 * this.pitch.dpr, 0, 2 * Math.PI);
        ctx.strokeStyle = C.text; ctx.lineWidth = 2 * this.pitch.dpr; ctx.stroke();
      }
      ctx.beginPath(); ctx.arc(X, Y, R, 0, 2 * Math.PI);
      ctx.fillStyle = C[p.team]; ctx.fill();
      ctx.lineWidth = 2 * this.pitch.dpr;
      ctx.strokeStyle = p.gk ? C.text : C.pitch; // goalkeepers wear a contrasting ring
      ctx.stroke();
      if (this.options.numbers) {
        ctx.fillStyle = C.onFill;
        ctx.font = `600 ${Math.round(R * 1.05)}px ${FONT}`;
        ctx.fillText(String(p.jersey), X, Y + 0.5);
      }
      if (this.options.speed) {
        const v = g.speed(k, i);
        if (v != null) {
          ctx.font = `${11 * this.pitch.dpr}px ${FONT}`;
          ctx.fillStyle = C.text;
          ctx.fillText(`${(v * 3.6).toFixed(0)}`, X, Y - R - 8 * this.pitch.dpr);
        }
      }
    }

    // Ball
    const bx = P[g.ballIndex * 2], by = P[g.ballIndex * 2 + 1];
    if (!Number.isNaN(bx)) {
      ctx.beginPath(); ctx.arc(px(bx), py(by), Math.max(4 * this.pitch.dpr, 0.55 * s), 0, 2 * Math.PI);
      ctx.fillStyle = C.ball; ctx.fill();
      ctx.lineWidth = 1.5 * this.pitch.dpr; ctx.strokeStyle = C.ballRing; ctx.stroke();
    }
  }

  _arrow(ctx, x1, y1, x2, y2, color, bold) {
    const d = this.pitch.dpr, ang = Math.atan2(y2 - y1, x2 - x1), head = 9 * d;
    ctx.strokeStyle = color; ctx.fillStyle = color;
    ctx.lineWidth = (bold ? 2.5 : 1.75) * d;
    ctx.setLineDash(bold ? [] : [5 * d, 4 * d]);
    ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2 - Math.cos(ang) * head * 0.8, y2 - Math.sin(ang) * head * 0.8); ctx.stroke();
    ctx.setLineDash([]);
    ctx.beginPath();
    ctx.moveTo(x2, y2);
    ctx.lineTo(x2 - head * Math.cos(ang - 0.4), y2 - head * Math.sin(ang - 0.4));
    ctx.lineTo(x2 - head * Math.cos(ang + 0.4), y2 - head * Math.sin(ang + 0.4));
    ctx.closePath(); ctx.fill();
  }

  // ---------------------------------------------------------------- side panel
  _updatePanel(force = false) {
    const g = this.game, k = Math.floor(this.t);
    const clock = g.clock(k);
    $("#clock").replaceChildren(g.clockTenths(this.t), el("small", { text: clock.half }));
    const seek = $("#seek");
    if (document.activeElement !== seek) seek.value = String(k);
    $("#scrub-fill").style.width = `${(k / (g.n - 1)) * 100}%`;
    if (k === this.lastK && !force) return;
    this.lastK = k;
    window.dispatchEvent(new CustomEvent("replay:time", { detail: k }));

    // Running totals up to now
    const last = g.lastEventIndex(k);
    const tally = { home: { goals: 0, shots: 0, passes: 0 }, away: { goals: 0, shots: 0, passes: 0 } };
    for (let j = 0; j <= last; j++) {
      const ev = g.events[j];
      if (ev.type === "PASS") tally[ev.team].passes++;
      else if (ev.type === "SHOT") { tally[ev.team].shots++; if (isGoal(ev)) tally[ev.team].goals++; }
    }
    $("#live-score").textContent = `${tally.home.goals} – ${tally.away.goals}`;
    $("#bug-score").textContent = `${tally.home.goals}–${tally.away.goals}`;
    $("#bug-clock").textContent = clock.label;
    $("#live-clock").textContent = `${clock.label} · ${clock.half}`;
    const poss = g.possessionUntil(k);
    const dist = { home: 0, away: 0 };
    g.players.forEach((p, i) => { dist[p.team] += g.distanceUntil(k, i); });
    const rows = [
      ["Possession", fmt.pct(poss.share), fmt.pct(1 - poss.share), poss.share],
      ["Passes", tally.home.passes, tally.away.passes],
      ["Shots", tally.home.shots, tally.away.shots],
      ["Distance (km)", fmt.km(dist.home), fmt.km(dist.away)],
    ];
    $("#live-rows").replaceChildren(...rows.map(([label, h, a, share]) => {
      const row = el("div", { class: "live-row" },
        el("div", { class: "lbl" }, el("b", { text: String(h) }), el("span", { text: label }), el("b", { text: String(a) })));
      if (share != null) {
        row.append(el("div", { class: "share-bar", style: { marginTop: "4px" } },
          el("span", { class: "h", style: { flex: String(Math.max(share, 0.001)) } }),
          el("span", { class: "a", style: { flex: String(Math.max(1 - share, 0.001)) } })));
      }
      return row;
    }));

    // Ticker
    const items = [];
    for (let j = last; j >= 0 && items.length < 7; j--) {
      const ev = g.events[j];
      if (ev.type === "CHALLENGE") continue;
      items.push(el("li", { class: isGoal(ev) ? "goal" : "" },
        el("span", { class: "t", text: g.clock(ev.s).label.slice(0, 5) }),
        el("span", { class: `key ${ev.team}`, style: { flex: "none", alignSelf: "center" } }),
        el("span", { text: describe(ev) })));
    }
    $("#ticker").replaceChildren(...items);

    // Selected player
    const box = $("#selected-player");
    if (this.selected == null) {
      box.replaceChildren(el("p", { class: "muted", text: "Click a player on the pitch to follow them." }));
      return;
    }
    const p = g.players[this.selected], st = g.statsById[p.id];
    const v = g.speed(k, this.selected);
    box.replaceChildren(
      el("div", { class: "sp-head" }, el("span", { class: `key ${p.team}` }), `${playerLabel(p)} · ${TEAM_NAME[p.team]}`),
      el("div", { class: "live-rows" },
        ...[["Speed now", v == null ? "–" : `${(v * 3.6).toFixed(1)} km/h`],
          ["Distance so far", `${fmt.km(g.distanceUntil(k, this.selected))} km`],
          ["Match top speed", `${fmt.dec1(st.top_speed_kmh)} km/h`],
          ["Sprints (match)", String(st.sprints)]].map(([a, b]) =>
          el("div", { class: "live-row" }, el("div", { class: "lbl" }, el("span", { text: a }), el("b", { text: b }))))),
    );
  }
}
