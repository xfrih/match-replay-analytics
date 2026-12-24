// Loads one exported game (see src/match_analytics/export.py for the file formats)
// and offers time-indexed access to positions, speeds, possession and events. A game with video
// (video.py) also loads its lookup table (pitch metres -> panorama pixels) and camera path.

const CARRIER_METRES = 3.0; // nearest player of the team in possession within this of the ball

async function fetchJSON(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`);
  return res.json();
}

async function fetchBinary(url, onProgress) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`);
  const total = Number(res.headers.get("Content-Length")) || 0;
  if (!res.body || !total || !onProgress) return res.arrayBuffer();
  const reader = res.body.getReader();
  const out = new Uint8Array(total);
  let received = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    if (received + value.length > out.length) {
      // Content-Length was the compressed size: fall back to concatenating chunks.
      return concatRest(out.subarray(0, received), value, reader);
    }
    out.set(value, received);
    received += value.length;
    onProgress(received / total);
  }
  return out.buffer.slice(0, received);
}

async function concatRest(head, chunk, reader) {
  const parts = [head, chunk];
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    parts.push(value);
  }
  const size = parts.reduce((s, p) => s + p.length, 0);
  const out = new Uint8Array(size);
  let offset = 0;
  for (const p of parts) { out.set(p, offset); offset += p.length; }
  return out.buffer;
}

export const loadIndex = () => fetchJSON("data/games.json");

const EVENT_KEYS = ["s", "e", "team", "type", "sub", "from", "to", "sx", "sy", "ex", "ey"];

export class Game {
  constructor(meta, stats, events, tracking, speed, possession, path = "", video = null) {
    this.meta = meta;
    this.path = path;
    this.video = video;
    this.stats = stats;
    this.n = meta.n_frames;
    this.fps = meta.fps;
    this.players = meta.players;
    this.nPlayers = meta.n_players;
    this.nEntities = meta.n_players + 1; // + ball
    this.ballIndex = meta.n_players;
    this.tracking = tracking;
    this.speedRaw = speed;
    this.possession = possession;
    this.events = events.map((row) => Object.fromEntries(EVENT_KEYS.map((k, i) => [k, row[i]])));
    this.teamOf = this.players.map((p) => p.team);
    this.playerById = Object.fromEntries(this.players.map((p) => [p.id, p]));
    this.statsById = Object.fromEntries(stats.players.map((p) => [p.player_id, p]));
    this._pos = new Float32Array(this.nEntities * 2);
    this._buildCumulative();
  }

  _buildCumulative() {
    const n = this.n, np = this.nPlayers, unit = this.meta.encoding.speed_unit;
    const missing = this.meta.encoding.speed_missing;
    const dt = 1 / this.fps;
    this.possCum = new Int32Array((n + 1) * 2);
    for (let k = 0; k < n; k++) {
      const p = this.possession[k];
      this.possCum[(k + 1) * 2] = this.possCum[k * 2] + (p === 1 ? 1 : 0);
      this.possCum[(k + 1) * 2 + 1] = this.possCum[k * 2 + 1] + (p === 2 ? 1 : 0);
    }
    // Cumulative distance per player (metres) from the smoothed speeds.
    this.distCum = new Float32Array((n + 1) * np);
    for (let k = 0; k < n; k++) {
      for (let i = 0; i < np; i++) {
        const q = this.speedRaw[k * np + i];
        const v = q === missing ? 0 : q * unit;
        this.distCum[(k + 1) * np + i] = this.distCum[k * np + i] + v * dt;
      }
    }
  }

  /** Raw position of entity i at sample k in metres, or null if missing. */
  raw(k, i) {
    const o = (k * this.nEntities + i) * 2;
    const x = this.tracking[o];
    if (x === this.meta.encoding.missing) return null;
    return [x * 0.1, this.tracking[o + 1] * 0.1];
  }

  /** Interpolated positions at fractional sample t: Float32Array [x0,y0,x1,y1,...], NaN = missing. */
  positionsAt(t) {
    const k = Math.max(0, Math.min(this.n - 1, Math.floor(t)));
    const k2 = Math.min(this.n - 1, k + 1);
    const f = t - k;
    const out = this._pos, miss = this.meta.encoding.missing, T = this.tracking, nE = this.nEntities;
    for (let i = 0; i < nE; i++) {
      const a = (k * nE + i) * 2, b = (k2 * nE + i) * 2;
      const ax = T[a], bx = T[b];
      if (ax === miss) { out[i * 2] = NaN; out[i * 2 + 1] = NaN; continue; }
      if (bx === miss || f === 0) { out[i * 2] = ax * 0.1; out[i * 2 + 1] = T[a + 1] * 0.1; continue; }
      out[i * 2] = (ax + (bx - ax) * f) * 0.1;
      out[i * 2 + 1] = (T[a + 1] + (T[b + 1] - T[a + 1]) * f) * 0.1;
    }
    return out;
  }

  /** Smoothed speed of player i at sample k in m/s, or null. */
  speed(k, i) {
    const q = this.speedRaw[k * this.nPlayers + i];
    return q === this.meta.encoding.speed_missing ? null : q * this.meta.encoding.speed_unit;
  }

  distanceUntil(k, i) { return this.distCum[(k + 1) * this.nPlayers + i]; }

  possessionUntil(k) {
    const h = this.possCum[(k + 1) * 2], a = this.possCum[(k + 1) * 2 + 1];
    return { home: h, away: a, share: h + a ? h / (h + a) : 0.5 };
  }

  periodAt(k) {
    let current = this.meta.periods[0];
    for (const p of this.meta.periods) if (k >= p.start) current = p;
    return current;
  }

  /** Attack direction (+1 towards +x) of a team at sample k. */
  direction(team, k) {
    const d = this.meta.home_direction[String(this.periodAt(k).period)];
    return team === "home" ? d : -d;
  }

  /** Match clock at sample k: {minute (float), label "mm:ss", half}. */
  clock(k) {
    const p = this.periodAt(k);
    const seconds = (k - p.start) / this.fps + p.start_minute * 60;
    const mm = Math.floor(seconds / 60), ss = Math.floor(seconds % 60);
    return {
      minute: seconds / 60,
      label: `${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}`,
      half: p.period === 1 ? "1st half" : "2nd half",
    };
  }

  /** "mm:ss.t" at fractional sample t (the transport clock). */
  clockTenths(t) {
    const p = this.periodAt(Math.floor(t));
    const seconds = Math.max(0, (t - p.start) / this.fps + p.start_minute * 60);
    const mm = Math.floor(seconds / 60), ss = seconds - mm * 60;
    return `${String(mm).padStart(2, "0")}:${ss.toFixed(1).padStart(4, "0")}`;
  }

  /** Index of the player on the ball in positions P at sample k: the nearest player of the team
   * in possession within CARRIER_METRES of the ball, or null. */
  carrier(P, k) {
    const code = this.possession[k];
    if (!code) return null;
    const team = code === 1 ? "home" : "away";
    const bx = P[this.ballIndex * 2], by = P[this.ballIndex * 2 + 1];
    if (Number.isNaN(bx)) return null;
    let best = null, bestD = CARRIER_METRES;
    for (let i = 0; i < this.nPlayers; i++) {
      if (this.teamOf[i] !== team || Number.isNaN(P[i * 2])) continue;
      const d = Math.hypot(P[i * 2] - bx, P[i * 2 + 1] - by);
      if (d < bestD) { bestD = d; best = i; }
    }
    return best;
  }

  /** Player of `team` wearing `jersey`, or undefined. */
  player(team, jersey) { return this.players.find((p) => p.team === team && p.jersey === jersey); }

  sampleAtMinute(minute) {
    const p = minute >= 45 ? this.meta.periods[1] : this.meta.periods[0];
    return Math.round(p.start + (minute - p.start_minute) * 60 * this.fps);
  }

  /** Index of the last event starting at or before sample k (-1 if none). */
  lastEventIndex(k) {
    let lo = 0, hi = this.events.length - 1, ans = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (this.events[mid].s <= k) { ans = mid; lo = mid + 1; } else hi = mid - 1;
    }
    return ans;
  }
}

export async function loadGame(entry, onProgress = () => {}) {
  const path = entry.path, base = `data/${path}`;
  const [meta, stats, events, videoMeta] = await Promise.all([
    fetchJSON(`${base}meta.json`), fetchJSON(`${base}stats.json`), fetchJSON(`${base}events.json`),
    entry.video ? fetchJSON(`${base}video.json`).catch(() => null) : null,
  ]);
  let pTrack = 0, pSpeed = 0;
  const report = () => onProgress(0.8 * pTrack + 0.2 * pSpeed);
  const [tracking, speed, possession, lut, camera] = await Promise.all([
    fetchBinary(`${base}tracking.bin`, (p) => { pTrack = p; report(); }),
    fetchBinary(`${base}speed.bin`, (p) => { pSpeed = p; report(); }),
    fetchBinary(`${base}possession.bin`),
    videoMeta ? fetchBinary(`${base}${videoMeta.lut.file}`) : null,
    videoMeta ? fetchBinary(`${base}${videoMeta.camera.file}`) : null,
  ]);
  const video = videoMeta && lut && camera
    ? { meta: videoMeta, lut: new Float32Array(lut), camera: new Int16Array(camera) } : null;
  return new Game(meta, stats, events, new Int16Array(tracking), new Uint8Array(speed), new Uint8Array(possession), path, video);
}
