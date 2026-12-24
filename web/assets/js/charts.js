// Minimal SVG line chart: 2px lines, hairline grid, crosshair tooltip listing every series,
// optional dashed reference line, a gap at half-time, and a table-view twin.

import { el, svg, niceTicks, showTooltip, hideTooltip } from "./util.js";

/**
 * @param {HTMLElement} host
 * @param {{xLabels: string[], tickEvery?: number[], series: {name, color, values}[],
 *          yFormat: (v)=>string, yMin?: number, yMax?: number, ref?: {value, label},
 *          breakAfter?: number, height?: number, tooltipTitle?: (i)=>string}} spec
 */
export function lineChart(host, spec) {
  const render = () => {
    const width = Math.max(320, host.clientWidth);
    const height = spec.height || 280;
    const m = { top: 14, right: 18, bottom: 30, left: 52 };
    const n = spec.xLabels.length;
    const gap = spec.breakAfter != null ? 0.8 : 0; // extra slot for the half-time break
    const slot = (i) => i + (spec.breakAfter != null && i > spec.breakAfter ? gap : 0);
    const span = slot(n - 1) || 1;
    const x = (i) => m.left + (slot(i) / span) * (width - m.left - m.right);

    const all = spec.series.flatMap((s) => s.values).filter((v) => v != null && Number.isFinite(v));
    if (spec.ref) all.push(spec.ref.value);
    let lo = spec.yMin ?? Math.min(...all), hi = spec.yMax ?? Math.max(...all);
    if (spec.yMin == null) lo = Math.min(lo, hi) - (hi - lo) * 0.1;
    const ticks = niceTicks(lo, hi, 5);
    lo = spec.yMin ?? ticks[0];
    hi = spec.yMax ?? ticks[ticks.length - 1];
    const y = (v) => m.top + (1 - (v - lo) / (hi - lo || 1)) * (height - m.top - m.bottom);

    const root = svg("svg", { viewBox: `0 0 ${width} ${height}`, width, height, role: "img", "aria-label": spec.ariaLabel || "line chart" });
    // grid + y ticks
    for (const t of ticks) {
      if (t < lo - 1e-9 || t > hi + 1e-9) continue;
      root.append(svg("line", { class: "gridline", x1: m.left, x2: width - m.right, y1: y(t), y2: y(t) }));
      root.append(svg("text", { x: m.left - 8, y: y(t) + 4, "text-anchor": "end", text: spec.yFormat(t) }));
    }
    root.append(svg("line", { class: "axis", x1: m.left, x2: width - m.right, y1: y(lo), y2: y(lo) }));
    // x ticks
    const tickIdx = spec.tickEvery || spec.xLabels.map((_, i) => i);
    for (const i of tickIdx) {
      root.append(svg("text", { x: x(i), y: height - 8, "text-anchor": "middle", text: spec.xLabels[i] }));
    }
    if (spec.breakAfter != null) {
      const bx = (x(spec.breakAfter) + x(spec.breakAfter + 1)) / 2;
      root.append(svg("line", { class: "gridline", x1: bx, x2: bx, y1: m.top, y2: y(lo) }));
      root.append(svg("text", { x: bx, y: m.top + 2, "text-anchor": "middle", text: "HT" }));
    }
    // reference line (over grid, under data). Its label sits in the half-time gap, the one place
    // no series is drawn; at the right edge it would collide with the end dots.
    if (spec.ref) {
      const hasGap = spec.breakAfter != null;
      const lx = hasGap ? (x(spec.breakAfter) + x(spec.breakAfter + 1)) / 2 : width - m.right;
      root.append(svg("line", { class: "ref", x1: m.left, x2: width - m.right, y1: y(spec.ref.value), y2: y(spec.ref.value) }));
      root.append(svg("text", {
        x: lx, y: y(spec.ref.value) - 6, "text-anchor": hasGap ? "middle" : "end", text: spec.ref.label,
        stroke: "var(--surface)", "stroke-width": 4, "paint-order": "stroke", // halo over the HT line
      }));
    }
    // series: one path per half so the line breaks at half-time
    const segments = spec.breakAfter != null ? [[0, spec.breakAfter], [spec.breakAfter + 1, n - 1]] : [[0, n - 1]];
    for (const s of spec.series) {
      for (const [a, b] of segments) {
        let d = "", pen = false;
        for (let i = a; i <= b; i++) {
          const v = s.values[i];
          if (v == null || !Number.isFinite(v)) { pen = false; continue; }
          d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
          pen = true;
        }
        root.append(svg("path", { d, fill: "none", stroke: s.color, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
      }
      // end dot on the last value
      const lastI = s.values.map((v, i) => (v != null ? i : -1)).filter((i) => i >= 0).pop();
      if (lastI != null) {
        root.append(svg("circle", { cx: x(lastI), cy: y(s.values[lastI]), r: 4, fill: s.color, stroke: "var(--surface)", "stroke-width": 2 }));
      }
    }
    // crosshair
    const cross = svg("line", { class: "crosshair", y1: m.top, y2: y(lo), visibility: "hidden" });
    const dots = spec.series.map((s) => svg("circle", { r: 4, fill: s.color, stroke: "var(--surface)", "stroke-width": 2, visibility: "hidden" }));
    root.append(cross, ...dots);
    const hit = svg("rect", { x: m.left, y: m.top, width: width - m.left - m.right, height: y(lo) - m.top, fill: "transparent", tabindex: 0 });
    let focusIdx = 0;
    const showAt = (i, clientX, clientY) => {
      cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
      spec.series.forEach((s, j) => {
        const v = s.values[i];
        if (v == null) { dots[j].setAttribute("visibility", "hidden"); return; }
        dots[j].setAttribute("cx", x(i)); dots[j].setAttribute("cy", y(v)); dots[j].setAttribute("visibility", "visible");
      });
      showTooltip(clientX, clientY, spec.tooltipTitle ? spec.tooltipTitle(i) : spec.xLabels[i],
        spec.series.map((s) => ({ color: s.color, value: s.values[i] == null ? "–" : spec.yFormat(s.values[i]), label: s.name })));
    };
    const nearest = (px) => {
      let best = 0, bd = Infinity;
      for (let i = 0; i < n; i++) { const d = Math.abs(x(i) - px); if (d < bd) { bd = d; best = i; } }
      return best;
    };
    hit.addEventListener("pointermove", (e) => {
      const r = root.getBoundingClientRect();
      const px = ((e.clientX - r.left) / r.width) * width;
      focusIdx = nearest(px);
      showAt(focusIdx, e.clientX, e.clientY);
    });
    const hide = () => { cross.setAttribute("visibility", "hidden"); dots.forEach((d) => d.setAttribute("visibility", "hidden")); hideTooltip(); };
    hit.addEventListener("pointerleave", hide);
    hit.addEventListener("blur", hide);
    hit.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
      e.preventDefault();
      focusIdx = Math.max(0, Math.min(n - 1, focusIdx + (e.key === "ArrowRight" ? 1 : -1)));
      const r = root.getBoundingClientRect();
      showAt(focusIdx, r.left + (x(focusIdx) / width) * r.width, r.top + 20);
    });
    hit.addEventListener("focus", () => { const r = root.getBoundingClientRect(); showAt(focusIdx, r.left + (x(focusIdx) / width) * r.width, r.top + 20); });
    root.append(hit);
    host.replaceChildren(root);
  };

  render();
  const ro = new ResizeObserver(() => { if (!host.dataset.tableView) render(); });
  ro.observe(host);
  return { rerender: render, disconnect: () => ro.disconnect() };
}

/** Table twin of a chart: first column labels, then one column per series. */
export function dataTable(columns, rows) {
  return el("table", {},
    el("thead", {}, el("tr", {}, ...columns.map((c, i) => el("th", { class: i === 0 ? "l" : "", text: c })))),
    el("tbody", {}, ...rows.map((r) => el("tr", {}, ...r.map((c, i) => el("td", { class: i === 0 ? "l" : "", text: c }))))));
}
