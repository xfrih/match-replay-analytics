// The video stage: highlight clips (published, cropped by the pipeline's virtual camera) or the
// full panorama the visitor opens from their own disk (never uploaded), kept in sync with the 2D
// replay, plus an overlay of player rings and speeds projected from the tracking data.
//
// Time bases: the replay counts 5 Hz samples `t`; the tracking counts 25 Hz frames g = t * step.
// A clip shows frames [clip.start, clip.end]. A half's panorama shows frame g at video frame
// g - half.start - half.offset (the sync offset measured by the pipeline, see video.py), and the
// browser plays video frame f at half.time_start + f / 25 (the container's start time of the
// stream: 1.0 s in the first-half panorama).

import { $, $$, el, svg, fmt, TEAM_NAME, withAlpha } from "./util.js";
import { playerLabel } from "./views.js";

const FPS = 25;
const PLAYER_HEIGHT_M = 1.85; // where the speed label sits above the feet
const RING_M = 0.6; // ellipse half-width under a player

export class VideoStage {
  constructor(game, replay) {
    this.game = game;
    this.replay = replay;
    this.meta = game.video.meta;
    this.lut = game.video.lut;
    this.camera = game.video.camera;
    this.step = game.meta.step;
    this.clips = this.meta.clips;
    this.halves = Object.fromEntries(this.meta.halves.map((h) => [h.period, h]));
    this.files = {}; // period -> object URL of a local file
    this.mode = "clip";
    this.clip = null;
    this.ended = false;
    this.blocked = false;
    this.current = null;
    this.src = null;
    this.driving = false;
    this.lastVideoT = null;
    this.mediaTime = null;
    this.options = { rings: true, speed: true };
    this.filter = "all";

    this.panel = $("#video-panel");
    this.box = $("#video-box");
    this.video = $("#video");
    this.canvas = $("#video-overlay");
    this.ctx = this.canvas.getContext("2d");
    this.panel.hidden = false;
    for (const node of document.querySelectorAll("[data-video-only]")) node.hidden = false;
    this._abort = new AbortController();
    this._bind();
    this._buildStrip();
    this._note();
    this.resize();
    // the video column changes the stage layout: let the replay pitch measure itself again
    window.dispatchEvent(new Event("resize"));
  }

  destroy() {
    this._abort.abort();
    this.video.pause();
    this.video.removeAttribute("src");
    this.video.load();
    this.panel.hidden = true;
    for (const node of document.querySelectorAll("[data-video-only]")) node.hidden = true;
    for (const url of Object.values(this.files)) URL.revokeObjectURL(url);
  }

  // ---------------------------------------------------------------- setup
  _bind() {
    const sig = { signal: this._abort.signal };
    const v = this.video;
    v.addEventListener("seeked", () => this.draw(), sig);
    v.addEventListener("loadeddata", () => { this.resize(); this.draw(); }, sig);
    v.addEventListener("waiting", () => this.box.classList.add("buffering"), sig);
    v.addEventListener("playing", () => this.box.classList.remove("buffering"), sig);
    if ("requestVideoFrameCallback" in HTMLVideoElement.prototype) {
      const onFrame = (_, m) => { this.mediaTime = m.mediaTime; this.draw(); v.requestVideoFrameCallback(onFrame); };
      v.requestVideoFrameCallback(onFrame);
    }
    this.box.addEventListener("click", (e) => {
      if (e.target.closest("button")) return;
      this.replay.toggle();
    }, sig);
    $("#video-play").addEventListener("click", () => this.replay.toggle(), sig);
    $("#video-nearest").addEventListener("click", () => {
      const ended = this.ended;
      this.selectClip(ended ? this.nextClip(this.replay.t) : this.nearestClip(this.replay.t), true);
      if (!this.replay.playing) this.replay.toggle();
    }, sig);
    const input = $("#video-file");
    for (const b of document.querySelectorAll("[data-open-video]")) b.addEventListener("click", () => input.click(), sig);
    input.addEventListener("change", () => { this._openFiles([...input.files]); input.value = ""; }, sig);
    for (const [key, id] of [["rings", "#opt-vrings"], ["speed", "#opt-vspeed"]]) {
      const box = $(id);
      this.options[key] = box.checked;
      box.addEventListener("change", () => { this.options[key] = box.checked; this.draw(); }, sig);
    }
    window.addEventListener("resize", () => { this.resize(); this.draw(); }, sig);
    $("#prev-clip").addEventListener("click", () => this.stepClip(-1), sig);
    $("#next-clip").addEventListener("click", () => this.stepClip(1), sig);
    $("#fullscreen").addEventListener("click", () => this.toggleFullscreen(), sig);
    document.addEventListener("fullscreenchange", () => { this.resize(); this.draw(); }, sig);
    for (const b of $$("#clip-filter button")) {
      b.addEventListener("click", () => {
        this.filter = b.dataset.filter;
        for (const o of $$("#clip-filter button")) o.setAttribute("aria-pressed", String(o === b));
        for (const item of $$("#clip-list .clip-item[data-clip]")) item.hidden = this.filter !== "all" && item.dataset.kind !== this.filter;
      }, sig);
    }
  }

  /** Previous / next highlight (by the current clip, or by time in full-match mode); plays it. */
  stepClip(dir) {
    const n = this.clips.length;
    if (!n) return;
    let c;
    const i = this.mode === "clip" ? this.clips.indexOf(this.clip) : -1;
    if (i >= 0) c = this.clips[(i + dir + n) % n];
    else {
      const g = this.replay.t * this.step;
      c = dir > 0 ? this.clips.find((x) => x.start > g) || this.clips[0]
        : [...this.clips].reverse().find((x) => x.end < g) || this.clips[n - 1];
    }
    this.selectClip(c, true);
    if (!this.replay.playing) this.replay.toggle();
  }

  toggleFullscreen() {
    const player = $("#player");
    if (document.fullscreenElement) document.exitFullscreen?.();
    else player.requestFullscreen?.().catch(() => {});
  }

  _clipLabel(c) {
    const kind = c.kind === "goal" ? "Goal" : "Chance";
    const p = c.jersey != null ? this.game.player(c.team, c.jersey) : null;
    const who = p ? playerLabel(p) : c.jersey != null ? `#${c.jersey}` : "";
    const clock = this.game.clock(Math.round(c.focus / this.step));
    return {
      title: `${Math.floor(c.minute) + 1}' ${kind}`,
      who: `${who ? `${who} · ` : ""}${TEAM_NAME[c.team]}`,
      sub: `${TEAM_NAME[c.team]}${c.jersey != null ? ` · #${c.jersey}` : ""}`,
      clock, seconds: Math.round((c.end - c.start) / FPS),
      score: c.kind === "goal" ? this._scoreAfter(c) : null,
    };
  }

  /** The score right after a goal clip, from the key events (within 10 s of its shot). */
  _scoreAfter(c) {
    const e = (this.game.stats.key_events || []).find((x) => x.kind === "goal" && x.team === c.team
      && Math.abs(x.frame - c.focus) <= 10 * FPS);
    return e?.score ? `${e.score.home}–${e.score.away}` : null;
  }

  _buildStrip() {
    const list = $("#clip-list");
    const play = () => svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, svg("path", { class: "fill", d: "M8.5 6v12l9.5-6z" }));
    const items = this.clips.map((c, i) => {
      const L = this._clipLabel(c);
      const index = `${String(i + 1).padStart(2, "0")}/${String(this.clips.length).padStart(2, "0")}`;
      const b = el("button", { type: "button", class: "clip-item", "aria-pressed": "false", "data-clip": c.id, "data-kind": c.kind,
        "aria-label": `Watch ${L.title}, ${L.who}, ${L.clock.label} ${L.clock.half}`, title: `${L.clock.label} · ${L.clock.half} · highlight ${index}` },
        // the clip's own poster frame (a published, cropped still); decorative, the text names it
        el("span", { class: "ci-thumb" },
          c.poster ? el("img", { src: `data/${this.game.path}${c.poster}`, alt: "", loading: "lazy", decoding: "async" }) : null,
          el("span", { class: `ci-tag ${c.kind}`, text: L.score ? `Goal ${L.score}` : c.kind === "goal" ? "Goal" : "Chance" }),
          el("span", { class: "ci-play" }, play()),
          el("span", { class: "ci-dur", text: `0:${String(L.seconds).padStart(2, "0")}` })),
        el("span", { class: "ci-text" }, el("b", { text: L.title }), el("span", { text: L.who })));
      b.addEventListener("click", () => { this.selectClip(c, true); if (!this.replay.playing) this.replay.toggle(); });
      return b;
    });
    const film = svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" },
      svg("rect", { x: 3.5, y: 4.5, width: 17, height: 15, rx: 2 }), svg("path", { d: "M7.5 4.5v15M16.5 4.5v15M3.5 9.5h4M3.5 14.5h4M16.5 9.5h4M16.5 14.5h4" }));
    const full = el("button", { type: "button", class: "clip-item full", "data-full": "1", "aria-pressed": "false",
      "aria-label": "Full match: play the panorama from your own copy" },
    el("span", { class: "ci-thumb film" }, film, el("span", { class: "ci-dur", text: "90'" })),
    el("span", { class: "ci-text" }, el("b", { text: "Full match" }), el("span", { text: "Your own copy of the video" })));
    full.addEventListener("click", () => {
      if (Object.keys(this.files).length) this.selectFull();
      else $("#video-file").click();
    });
    list.replaceChildren(...items, full);
    $("#clip-count").textContent = String(this.clips.length);
    this._marks();
  }

  _note() {
    const src = this.meta.source || {};
    const sizes = this.meta.halves.map((h) => h.file).join(" and ");
    $("#video-note").replaceChildren(
      `Highlights: ${src.name || "the dataset"} (${src.license || ""}), cropped by this project's virtual camera. `,
      `For the whole match, open ${sizes} (download from `, el("a", { href: src.url, text: "the dataset" }),
      "): it plays from your disk and is never uploaded.");
    const cal = this.meta.calibration || {};
    const held = cal.held_out || {};
    const pct = Object.values(held).map((h) => fmt.pct(h.within_10px));
    $("#method-video").textContent = `${cal.method || ""} Offsets: ${Object.entries(cal.offsets || {}).map(([p, o]) => `half ${p} ${o} frames`).join(", ")}. `
      + `Held-out frames: ${pct.join(" and ")} of tracked players within 10 px of a detected player `
      + `(${Object.values(cal.held_out_without_correction || {}).map((h) => fmt.pct(h.within_10px)).join(" and ")} without the correction).`;
  }

  _marks() {
    const box = $("#scrub-marks");
    box.querySelectorAll(".scrub-clip").forEach((n) => n.remove());
    const n = this.game.n - 1;
    for (const c of this.clips) {
      box.append(el("div", { class: "scrub-clip", style: { left: `${(c.start / this.step / n) * 100}%`, width: `${((c.end - c.start) / this.step / n) * 100}%` } }));
    }
  }

  _pressChips() {
    for (const b of document.querySelectorAll("#clip-list .clip-item")) {
      const on = b.dataset.full ? this.mode === "full" : this.mode === "clip" && this.clip?.id === b.dataset.clip;
      b.setAttribute("aria-pressed", String(on));
    }
  }

  // ---------------------------------------------------------------- sources
  /** Show a clip and move the replay to its first frame (or keep the replay where it is if
   * it is already inside the clip). */
  selectClip(c, fromStart = false) {
    if (!c) return;
    this.mode = "clip";
    this.clip = c;
    this._pressChips();
    const t = this.replay.t * this.step;
    if (fromStart || t < c.start || t > c.end) this.replay.seek(c.start / this.step);
    else this.sync(this.replay.t, this.replay.playing, this.replay.speed);
    // a horizontal list (narrow screens) scrolls itself; never scroll the page
    const list = $("#clip-list"), item = $("#clip-list [aria-pressed='true']");
    if (item && list.scrollWidth > list.clientWidth + 1) list.scrollTo({ left: Math.max(0, item.offsetLeft - list.offsetLeft - 12), behavior: "smooth" });
  }

  selectFull() {
    this.mode = "full";
    this._pressChips();
    this.sync(this.replay.t, this.replay.playing, this.replay.speed);
  }

  nearestClip(t) {
    const g = t * this.step;
    let best = null, bestD = Infinity;
    for (const c of this.clips) {
      const d = g < c.start ? c.start - g : g > c.end ? g - c.end : 0;
      if (d < bestD) { bestD = d; best = c; }
    }
    return best;
  }

  /** Before a jump to sample t: in clip mode, switch to a clip that shows it (if one does). */
  prefer(t) {
    if (this.mode !== "clip") return;
    const g = t * this.step;
    const c = this.clips.find((x) => g >= x.start && g <= x.end);
    if (c && c !== this.clip) { this.clip = c; this._pressChips(); }
  }

  /** First clip starting after sample t (wrapping to the first). */
  nextClip(t) {
    const g = t * this.step;
    return this.clips.find((c) => c.start > g) || this.clips[0];
  }

  async _openFiles(files) {
    for (const f of files) {
      let period = null;
      for (const h of Object.values(this.halves)) if (f.name === h.file) period = h.period;
      if (period == null && /1st/i.test(f.name)) period = 1;
      if (period == null && /2nd/i.test(f.name)) period = 2;
      if (period == null) period = await this._periodByDuration(f);
      if (period == null || !this.halves[period]) {
        $("#video-note").textContent = `${f.name}: not one of ${this.meta.halves.map((h) => h.file).join(", ")}.`;
        continue;
      }
      if (this.files[period]) URL.revokeObjectURL(this.files[period]);
      this.files[period] = URL.createObjectURL(f);
    }
    if (!Object.keys(this.files).length) return;
    const full = $("#clip-list [data-full]");
    const halves = Object.keys(this.files).map((p) => (p === "1" ? "1st half" : "2nd half")).join(" + ");
    full.querySelector(".ci-text span").textContent = `Your file · ${halves}`;
    this.src = null;
    this.selectFull();
  }

  _periodByDuration(file) {
    return new Promise((resolve) => {
      const probe = document.createElement("video");
      probe.preload = "metadata";
      const url = URL.createObjectURL(file);
      probe.onloadedmetadata = () => {
        const frames = probe.duration * FPS;
        URL.revokeObjectURL(url);
        const hit = Object.values(this.halves).find((h) => Math.abs(h.frames - frames) < 50);
        resolve(hit ? hit.period : null);
      };
      probe.onerror = () => { URL.revokeObjectURL(url); resolve(null); };
      probe.src = url;
    });
  }

  /** What the current mode can show at sample t: {key, url, time (s), clip?, half?} or null. */
  coverage(t) {
    const g = t * this.step;
    if (this.mode === "clip") {
      const c = this.clip;
      if (!c || g < c.start || g > c.end + 0.5) return null;
      return { key: `clip:${c.id}`, url: `data/${this.game.path}${c.file}`, time: (g - c.start) / FPS, clip: c };
    }
    const period = this.game.periodAt(Math.floor(t)).period;
    const h = this.halves[period];
    if (!h || !this.files[period]) return null;
    const f = g - h.start - h.offset;
    if (f < 0 || f > h.frames - 1) return null;
    return { key: `full:${period}`, url: this.files[period], time: (h.time_start || 0) + f / FPS, half: h };
  }

  /** Sample index shown by the video right now (fractional). */
  videoSample() {
    const cov = this.current;
    if (!cov) return null;
    const v = this.video;
    const time = !v.paused && this.mediaTime != null ? this.mediaTime : v.currentTime;
    const g = cov.clip ? cov.clip.start + time * FPS
      : cov.half.start + cov.half.offset + (time - (cov.half.time_start || 0)) * FPS;
    return g / this.step;
  }

  /**
   * Keep the video on replay time t. Returns {driving, t?, ended?}: while the video plays it is
   * the clock (driving, t = the frame on screen); `ended` when playback ran past the source.
   */
  sync(t, playing, speed, force = false) {
    const v = this.video;
    let cov = this.coverage(t);
    if (cov && this.src === cov.key && v.error) cov = null; // a file the browser cannot play
    // An ended clip would restart on play(): past its end the 2D replay carries on alone, and
    // a paused replay at the end keeps the "next highlight" prompt (until the user seeks).
    if (force) this.ended = false;
    let finished = false;
    if (!force && cov?.clip && this.src === cov.key && v.ended && (playing || this.ended)) {
      finished = playing && this.driving;
      cov = null;
    }
    if (cov) this.ended = false;
    else if (finished || (this.driving && playing)) this.ended = true;
    this.current = cov;
    this._empty(!cov);
    if (!cov) {
      if (!v.paused) v.pause();
      this.driving = false;
      this._badge();
      $("#video-play").hidden = true;
      this.draw();
      return { driving: false, ended: finished };
    }
    if (this.src !== cov.key) {
      this.src = cov.key;
      this.mediaTime = null;
      v.src = cov.url; // no poster: it would show the shot frame under the overlay of another
      v.currentTime = cov.time;
      this.box.classList.toggle("full", !cov.clip);
      this._badge();
    }
    else if (force && Math.abs(v.currentTime - cov.time) > 0.5 / FPS) {
      v.currentTime = cov.time;
      this.mediaTime = null;
    }
    this._badge();
    $("#video-play").hidden = playing && !this.blocked;
    const rate = Math.min(speed, 16);
    if (v.playbackRate !== rate) v.playbackRate = rate;
    if (playing && this.blocked) { this.draw(); return { driving: false }; }
    if (playing) {
      if (v.paused) {
        if (Math.abs(v.currentTime - cov.time) > 0.1) v.currentTime = cov.time;
        v.play().catch((err) => { if (err.name === "NotAllowedError") this.blocked = true; });
      }
      this.driving = !v.paused && v.readyState >= 2 && !v.seeking;
      if (this.driving) {
        const tv = this.videoSample();
        return { driving: true, t: tv };
      }
      return { driving: false, waiting: true };
    }
    if (!v.paused) v.pause();
    this.driving = false;
    if (this.lastVideoT !== t && Math.abs(v.currentTime - cov.time) > 0.5 / FPS) v.currentTime = cov.time;
    this.lastVideoT = t;
    this.draw();
    return { driving: false };
  }

  /** Badge on the video and the stage title: what is on screen. Updates when the source changes. */
  _badge() {
    const badge = $("#video-badge");
    const cov = this.current;
    const key = cov ? cov.key : null;
    if (key === this._badgeKey) return;
    this._badgeKey = key;
    let title, sub;
    if (!cov) {
      badge.textContent = "";
      title = "2D replay";
      sub = this.mode === "full" ? "No video file for this moment" : "No highlight covers this moment";
    } else if (cov.clip) {
      const L = this._clipLabel(cov.clip);
      const i = this.clips.indexOf(cov.clip) + 1;
      badge.textContent = `Highlight ${i}/${this.clips.length}`;
      title = `${L.title} · ${L.who}`;
      sub = `${L.clock.half} · ${L.clock.label} · ${L.seconds} s clip · ball-following virtual camera`;
    } else {
      const half = cov.half.period === 1 ? "1st half" : "2nd half";
      badge.textContent = `Full match · ${half}`;
      title = `Full match · ${half}`;
      sub = "Your file · ball-following virtual camera over the panorama";
    }
    $("#stage-title").textContent = title;
    $("#stage-sub").textContent = sub;
  }

  _empty(show) {
    const box = $("#video-empty");
    box.hidden = !show;
    if (!show) return;
    const ended = this.ended && this.mode === "clip";
    $("#video-nearest").textContent = ended ? "Watch the next highlight" : "Watch the nearest highlight";
    let text;
    if (this.mode === "full") {
      const period = this.game.periodAt(Math.floor(this.replay.t)).period;
      text = this.files[period]
        ? "The video does not cover this moment (the camera started a second after the tracking)."
        : `Open the ${period === 1 ? "1st" : "2nd"}-half video (${this.halves[period]?.file || ""}) to watch this half.`;
    } else if (ended) {
      text = "End of the highlight. Press play to keep watching on the 2D pitch, pick another highlight, or open the full match video.";
    } else {
      text = "No highlight covers this moment. The 2D pitch below has the whole match.";
    }
    $("#video-empty-text").textContent = text;
  }

  // ---------------------------------------------------------------- geometry
  resize() {
    const r = this.box.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    this.boxW = r.width;
    this.boxH = r.height;
    this.dpr = dpr;
    this.canvas.width = Math.round(r.width * dpr);
    this.canvas.height = Math.round(r.height * dpr);
  }

  /** Camera window (cx, cy, w) at fractional sample s, interpolated like the pipeline does. */
  windowAt(s) {
    const n = this.camera.length / 3;
    const k = Math.max(0, Math.min(n - 1, Math.floor(s)));
    const k2 = Math.min(n - 1, k + 1), f = Math.max(0, s - k);
    const C = this.camera;
    return [0, 1, 2].map((j) => C[k * 3 + j] + (C[k2 * 3 + j] - C[k * 3 + j]) * f);
  }

  /** Panorama pixel of a pitch point (metres), bilinear in the lookup table. */
  pano(x, y) {
    const L = this.meta.lut, T = this.lut;
    const fx = Math.max(0, Math.min(L.nx - 1.001, (x - L.x0) / L.step));
    const fy = Math.max(0, Math.min(L.ny - 1.001, (y - L.y0) / L.step));
    const i = Math.floor(fx), j = Math.floor(fy), a = fx - i, b = fy - j;
    const at = (jj, ii, c) => T[(jj * L.nx + ii) * 2 + c];
    const lerp = (c) => (1 - b) * ((1 - a) * at(j, i, c) + a * at(j, i + 1, c)) + b * ((1 - a) * at(j + 1, i, c) + a * at(j + 1, i + 1, c));
    return [lerp(0), lerp(1)];
  }

  // ---------------------------------------------------------------- drawing
  draw() {
    const ctx = this.ctx, d = this.dpr || 1;
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    const cov = this.current;
    if (!cov || !this.boxW || this.video.readyState < 2 || this.video.seeking) return;
    const s = this.videoSample() ?? this.replay.t;
    const [cx, cy, w] = this.windowAt(s);
    const h = w / this.meta.camera.aspect;
    const k = this.boxW / w;
    if (!cov.clip) {
      // the full panorama: move and scale the <video> so the window fills the box
      const V = this.video.style;
      V.width = `${this.meta.frame.width * k}px`;
      V.height = `${this.meta.frame.height * k}px`;
      V.transform = `translate(${-(cx - w / 2) * k}px, ${-(cy - h / 2) * k}px)`;
    } else if (this.video.style.transform) {
      this.video.style.width = this.video.style.height = this.video.style.transform = "";
    }
    if (!this.options.rings && !this.options.speed) return;
    const g = this.game, P = g.positionsAt(s), C = this.replay.colors;
    const view = (x, y) => {
      const [u, v] = this.pano(x, y);
      return [(u - (cx - w / 2)) * k * d, (v - (cy - h / 2)) * k * d];
    };
    const kk = Math.floor(s);
    const carrier = g.carrier(P, kk);
    ctx.lineWidth = 2 * d;
    ctx.textAlign = "center";
    ctx.textBaseline = "bottom";
    ctx.font = `600 ${Math.round(11 * d)}px Geist, system-ui, sans-serif`;
    // the player on the ball first, then the fastest: their labels win when labels collide
    const order = [];
    for (let i = 0; i < g.nPlayers; i++) if (!Number.isNaN(P[i * 2])) order.push(i);
    const rank = (i) => (i === carrier ? Infinity : g.speed(kk, i) ?? -1);
    order.sort((a, b) => rank(b) - rank(a));
    const taken = [];
    for (const i of order) {
      const x = P[i * 2], y = P[i * 2 + 1];
      const [X, Y] = view(x, y);
      if (X < -40 * d || Y < -40 * d || X > this.canvas.width + 40 * d || Y > this.canvas.height + 80 * d) continue;
      const [ax] = view(x - 0.5, y), [bx] = view(x + 0.5, y);
      const pxm = Math.abs(bx - ax); // device px per metre here
      const team = g.players[i].team;
      if (this.options.rings) {
        const rx = Math.max(6 * d, RING_M * pxm), ry = rx * 0.34;
        ctx.beginPath();
        ctx.ellipse(X, Y, rx, ry, 0, 0, 2 * Math.PI);
        ctx.strokeStyle = withAlpha(C[team], 0.95);
        ctx.lineWidth = 2 * d;
        ctx.stroke();
        if (i === carrier || i === this.replay.selected) {
          ctx.beginPath();
          ctx.ellipse(X, Y - 0.1 * pxm, rx * 1.45, ry * 1.6, 0, 0, 2 * Math.PI);
          ctx.strokeStyle = i === carrier ? C.accent : C.text;
          ctx.lineWidth = 2.5 * d;
          ctx.stroke();
        }
      }
      if (this.options.speed) {
        const v = g.speed(kk, i);
        if (v != null) {
          const label = `${Math.round(v * 3.6)} km/h`;
          const top = Y - PLAYER_HEIGHT_M * pxm * 0.95 - 4 * d;
          const half = ctx.measureText(label).width / 2 + 2 * d, lh = 13 * d;
          const box = [X - half, top - lh, X + half, top];
          if (taken.some((b) => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1])) continue;
          taken.push(box);
          ctx.lineWidth = 3 * d;
          ctx.strokeStyle = "rgba(8,14,20,0.85)";
          ctx.strokeText(label, X, top);
          ctx.fillStyle = C.text;
          ctx.fillText(label, X, top);
        }
      }
    }
  }
}
