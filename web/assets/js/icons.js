// Small SVG icons for the timeline, the momentum chart and the stats card. Drawn from basic
// shapes in a 32 x 32 box; `bg` adds the round chip behind them.

import { svg } from "./util.js";

const GREEN = "#2fbf71", RED = "#e5484d", YELLOW = "#f5c518", WHITE = "#f4f6f8", INK = "#0e0e10";

const DRAW = {
  goal: () => [
    svg("circle", { cx: 16, cy: 16, r: 9.5, fill: WHITE, stroke: INK, "stroke-width": 1 }),
    svg("path", { d: "M16 11.2 L20.4 14.4 L18.7 19.6 L13.3 19.6 L11.6 14.4 Z", fill: INK }),
    svg("path", {
      d: "M16 11.2 V6.6 M20.4 14.4 L24.9 13 M18.7 19.6 L21.5 23.6 M13.3 19.6 L10.5 23.6 M11.6 14.4 L7.1 13",
      stroke: INK, "stroke-width": 1.3, fill: "none",
    }),
  ],
  own_goal: () => [
    svg("circle", { cx: 16, cy: 16, r: 9.5, fill: RED }),
    svg("path", { d: "M16 11.2 L20.4 14.4 L18.7 19.6 L13.3 19.6 L11.6 14.4 Z", fill: WHITE }),
  ],
  yellow_card: () => [svg("rect", { x: 11, y: 8.5, width: 10, height: 15, rx: 1.8, fill: YELLOW, transform: "rotate(10 16 16)" })],
  red_card: () => [svg("rect", { x: 11, y: 8.5, width: 10, height: 15, rx: 1.8, fill: RED, transform: "rotate(10 16 16)" })],
  substitution: () => [
    svg("path", { d: "M9.5 14 A7 7 0 0 1 21.6 10.4", stroke: GREEN, "stroke-width": 2.6, fill: "none", "stroke-linecap": "round" }),
    svg("path", { d: "M23.6 6.8 L22.6 12.4 L17.4 10.6 Z", fill: GREEN }),
    svg("path", { d: "M22.5 18 A7 7 0 0 1 10.4 21.6", stroke: RED, "stroke-width": 2.6, fill: "none", "stroke-linecap": "round" }),
    svg("path", { d: "M8.4 25.2 L9.4 19.6 L14.6 21.4 Z", fill: RED }),
  ],
  corner: () => [
    svg("path", { d: "M6 25 A9 9 0 0 1 15 25 Z", fill: GREEN }),
    svg("line", { x1: 10.5, y1: 25, x2: 10.5, y2: 7, stroke: WHITE, "stroke-width": 1.8, "stroke-linecap": "round" }),
    svg("path", { d: "M11.4 7.5 L22 10.5 L11.4 14 Z", fill: RED }),
  ],
  whistle: () => [
    svg("circle", { cx: 13.5, cy: 18, r: 6.5, fill: YELLOW }),
    svg("rect", { x: 14, y: 11.5, width: 11, height: 5.5, rx: 1.5, fill: YELLOW }),
    svg("circle", { cx: 13.5, cy: 18, r: 2.2, fill: INK }),
    svg("path", { d: "M8 8.5 L9.6 11 M12.5 6.5 L12.9 9.6 M17 7 L16 9.8", stroke: YELLOW, "stroke-width": 1.5, "stroke-linecap": "round" }),
  ],
  video: () => [
    svg("rect", { x: 5, y: 9, width: 16, height: 14, rx: 3, fill: "none", stroke: WHITE, "stroke-width": 2 }),
    svg("path", { d: "M21 14 L27 10.5 V21.5 L21 18 Z", fill: WHITE }),
  ],
};

export const ICON_LABEL = {
  goal: "Goal", own_goal: "Own goal", substitution: "Substitution", yellow_card: "Yellow card",
  red_card: "Red card", corner: "Corner", whistle: "Kick-off, half-time, full time",
};

/** <svg class="icon"> for `name`; `bg` draws the round chip. */
export function icon(name, { bg = true, title = null } = {}) {
  const root = svg("svg", { class: `icon icon-${name}`, viewBox: "0 0 32 32", "aria-hidden": title ? null : "true", role: title ? "img" : null });
  if (title) root.append(svg("title", { text: title }));
  if (bg) root.append(svg("circle", { cx: 16, cy: 16, r: 16, fill: "var(--surface-3)" }));
  root.append(...(DRAW[name] || DRAW.goal)());
  return root;
}
