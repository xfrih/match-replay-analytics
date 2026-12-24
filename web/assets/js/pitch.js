// Pitch geometry shared by the canvas replay and the SVG charts.
// Coordinates are metres, origin at the centre spot, +x right, +y up (towards the top touchline).

import { svg } from "./util.js";

export const L = 105, W = 68, MARGIN = 3;
const STRIPES = 14; // mowing stripes across the length, 7.5 m each

/** [x0, width] in metres of every second mowing stripe. */
const stripes = () => Array.from({ length: STRIPES / 2 }, (_, i) => [-L / 2 + (2 * i + 1) * (L / STRIPES), L / STRIPES]);

/** Line segments and arcs of the markings, as drawing commands in metres. */
function markings(draw) {
  const hl = L / 2, hw = W / 2;
  draw.rect(-hl, -hw, L, W);
  draw.line(0, -hw, 0, hw);
  draw.circle(0, 0, 9.15);
  draw.dot(0, 0, 0.35);
  for (const s of [-1, 1]) {
    const gx = s * hl;
    // penalty area 16.5 m deep, 40.32 m wide; goal area 5.5 m deep, 18.32 m wide
    draw.rect(s > 0 ? gx - 16.5 : gx, -20.16, 16.5, 40.32);
    draw.rect(s > 0 ? gx - 5.5 : gx, -9.16, 5.5, 18.32);
    draw.dot(gx - s * 11, 0, 0.35);
    // penalty arc: the part of the 9.15 m circle around the spot outside the box
    const a = Math.acos((16.5 - 11) / 9.15);
    if (s > 0) draw.arc(gx - 11, 0, 9.15, Math.PI - a, Math.PI + a);
    else draw.arc(gx + 11, 0, 9.15, -a, a);
    // goal: 7.32 m wide, drawn 1.5 m behind the line
    draw.rect(s > 0 ? gx : gx - 1.5, -3.66, 1.5, 7.32);
  }
}

// ------------------------------------------------------------------ canvas
export class CanvasPitch {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.cache = document.createElement("canvas");
    this.resize();
  }

  resize() {
    const dpr = window.devicePixelRatio || 1;
    const cssW = this.canvas.clientWidth || 1110;
    const cssH = cssW * (W + 2 * MARGIN) / (L + 2 * MARGIN);
    this.canvas.width = Math.round(cssW * dpr);
    this.canvas.height = Math.round(cssH * dpr);
    this.canvas.style.height = `${cssH}px`;
    this.dpr = dpr;
    this.scale = (cssW / (L + 2 * MARGIN)) * dpr; // device px per metre
    this.cache.width = this.canvas.width;
    this.cache.height = this.canvas.height;
  }

  px(x) { return (x + L / 2 + MARGIN) * this.scale; }
  py(y) { return (W / 2 - y + MARGIN) * this.scale; }
  /** Device pixels -> metres. */
  toMetres(dx, dy) { return [dx / this.scale - L / 2 - MARGIN, W / 2 + MARGIN - dy / this.scale]; }

  renderBackground(colors) {
    const c = this.cache.getContext("2d");
    c.fillStyle = colors.pitch;
    c.fillRect(0, 0, this.cache.width, this.cache.height);
    c.fillStyle = colors.stripe;
    for (const [x0, w] of stripes()) c.fillRect(this.px(x0), 0, w * this.scale, this.cache.height);
    c.strokeStyle = colors.line;
    c.fillStyle = colors.line;
    c.lineWidth = Math.max(1, 0.12 * this.scale);
    const P = this;
    markings({
      rect(x, y, w, h) { c.strokeRect(P.px(x), P.py(y + h), w * P.scale, h * P.scale); },
      line(x1, y1, x2, y2) { c.beginPath(); c.moveTo(P.px(x1), P.py(y1)); c.lineTo(P.px(x2), P.py(y2)); c.stroke(); },
      circle(x, y, r) { c.beginPath(); c.arc(P.px(x), P.py(y), r * P.scale, 0, 2 * Math.PI); c.stroke(); },
      dot(x, y, r) { c.beginPath(); c.arc(P.px(x), P.py(y), r * P.scale, 0, 2 * Math.PI); c.fill(); },
      // canvas y grows downward, so angles are mirrored
      arc(x, y, r, a0, a1) { c.beginPath(); c.arc(P.px(x), P.py(y), r * P.scale, -a1, -a0); c.stroke(); },
    });
  }

  drawBackground() { this.ctx.drawImage(this.cache, 0, 0); }
}

// ------------------------------------------------------------------ svg
/** An SVG pitch in metre units (y flipped so +y is up). Returns {root, layer, sx, sy}. */
export function svgPitch({ caption } = {}) {
  const hl = L / 2, hw = W / 2, m = MARGIN;
  const root = svg("svg", {
    class: "pitch-svg", viewBox: `${-hl - m} ${-hw - m} ${L + 2 * m} ${W + 2 * m}`, role: "img",
  });
  const lines = svg("g", {});
  root.append(svg("rect", { class: "turf", x: -hl - m, y: -hw - m, width: L + 2 * m, height: W + 2 * m, rx: 1.5 }));
  for (const [x0, w] of stripes()) root.append(svg("rect", { class: "stripe", x: x0, y: -hw - m, width: w, height: W + 2 * m }));
  root.append(lines);
  const sy = (y) => -y;
  markings({
    rect(x, y, w, h) { lines.append(svg("rect", { class: "line", x, y: sy(y + h), width: w, height: h })); },
    line(x1, y1, x2, y2) { lines.append(svg("line", { class: "line", x1, y1: sy(y1), x2, y2: sy(y2) })); },
    circle(x, y, r) { lines.append(svg("circle", { class: "line", cx: x, cy: sy(y), r })); },
    dot(x, y, r) { lines.append(svg("circle", { class: "spot", cx: x, cy: sy(y), r })); },
    arc(x, y, r, a0, a1) {
      const p0 = [x + r * Math.cos(a0), sy(y + r * Math.sin(a0))];
      const p1 = [x + r * Math.cos(a1), sy(y + r * Math.sin(a1))];
      lines.append(svg("path", { class: "line", d: `M${p0[0]},${p0[1]} A${r},${r} 0 0 0 ${p1[0]},${p1[1]}` }));
    },
  });
  if (caption) {
    root.append(svg("text", { class: "caption", x: -hl, y: -hw - 0.9, text: caption }));
  }
  const layer = svg("g", {});
  root.append(layer);
  return { root, layer, sx: (x) => x, sy };
}

/** "Attack →" marker drawn under the pitch's bottom touchline. */
export function attackArrow(pitch, label = "Attack") {
  const y = W / 2 + 1.9;
  pitch.root.append(
    svg("text", { class: "caption", x: 0, y, "text-anchor": "middle", text: `${label} →` }),
  );
}
