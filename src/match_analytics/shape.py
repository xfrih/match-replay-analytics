"""Team shape: width, depth, convex-hull area, defensive-line height, centroid.

All metrics use the 10 outfield players (goalkeeper excluded) and attack-normalised x,
so a larger `def_line_m` always means a higher line, whichever way the team attacks.
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd

from . import config
from .clip import TEAMS, Clip
from .events import lineup_window
from .possession import CODES, NONE


def hull_area(points: np.ndarray) -> float:
    """Area (m²) of the convex hull of 2-D points (Andrew's monotone chain + shoelace).

    Hand-rolled because it runs ~60k times per match on <= 10 points, where the per-call
    overhead of scipy's Qhull dominated the whole pipeline.
    """
    pts = sorted(map(tuple, points))
    if len(pts) < 3:
        return 0.0

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list = []
    for q in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], q) <= 0:
            lower.pop()
        lower.append(q)
    upper: list = []
    for q in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], q) <= 0:
            upper.pop()
        upper.append(q)
    hull = lower[:-1] + upper[:-1]
    if len(hull) < 3:
        return 0.0
    hx = np.array([h[0] for h in hull])
    hy = np.array([h[1] for h in hull])
    return float(0.5 * abs(np.dot(hx, np.roll(hy, -1)) - np.dot(hy, np.roll(hx, -1))))


def shape_metrics(pts: np.ndarray) -> pd.DataFrame:
    """Shape metrics for a stack of frames. `pts`: (n_frames, k, 2), attack-normalised
    (team attacks +x), NaN for absent players. Every frame needs >= 4 players present."""
    valid = ~np.isnan(pts[..., 0])
    count = valid.sum(axis=1)
    x, y = pts[..., 0], pts[..., 1]
    # Defensive line: mean x of the four deepest outfield players.
    xs = np.sort(np.where(valid, x, np.inf), axis=1)
    n_deep = np.minimum(count, 4)
    take = np.arange(pts.shape[1])[None, :] < n_deep[:, None]
    deep_mean = np.where(take, xs, 0.0).sum(axis=1) / n_deep
    cx, cy = np.nanmean(x, axis=1), np.nanmean(y, axis=1)
    return pd.DataFrame(
        {
            "width": np.nanmax(y, axis=1) - np.nanmin(y, axis=1),
            "depth": np.nanmax(x, axis=1) - np.nanmin(x, axis=1),
            "area": [hull_area(p[v]) for p, v in zip(pts, valid)],
            "def_line_m": deep_mean + config.HALF_LENGTH,
            "centroid_x": cx + config.HALF_LENGTH,  # metres from own goal line
            "stretch": np.nanmean(np.hypot(x - cx[:, None], y - cy[:, None]), axis=1),
        }
    )


def team_shape_timeseries(
    clip: Clip, possession: np.ndarray, step: int = config.SHAPE_SAMPLE_STEP
) -> pd.DataFrame:
    """Shape metrics for both teams every `step` frames."""
    minute = clip.match_minute()
    frames = np.arange(0, clip.n_frames, step)
    parts = []
    for team in TEAMS:
        cols = clip.team_columns(team)
        outfield = cols[~clip.players.loc[cols, "is_gk"].to_numpy()]
        direction = clip.direction_per_frame(team)[frames]
        # Flipping both axes is a 180° rotation, so the pitch stays the right way round.
        pts = clip.xy[frames][:, outfield] * direction[:, None, None]
        keep = (~np.isnan(pts[..., 0])).sum(axis=1) >= 4
        f = frames[keep]
        df = shape_metrics(pts[keep])
        state = possession[f]
        df["frame"] = f
        df["period"] = clip.period[f]
        df["minute"] = minute[f]
        df["team"] = team
        df["phase"] = np.where(state == NONE, "none", np.where(state == CODES[team], "in", "out"))
        parts.append(df)
    return pd.concat(parts, ignore_index=True)


def shape_by_phase(shape: pd.DataFrame) -> pd.DataFrame:
    """Average shape per team and phase (in / out of possession)."""
    metrics = ["width", "depth", "area", "def_line_m", "centroid_x", "stretch"]
    df = shape[shape["phase"] != "none"]
    return df.groupby(["team", "phase"])[metrics].mean().round(1)


def average_positions(
    clip: Clip, possession: np.ndarray, step: int = config.SHAPE_SAMPLE_STEP
) -> pd.DataFrame:
    """Mean attack-normalised position of each player, in and out of possession, over the
    team's most-used lineup (so substitutes do not stack on top of the players they replaced).
    """
    minute = clip.match_minute()
    rows = []
    for team in TEAMS:
        start, end, cols = lineup_window(clip, team)
        frames = np.arange(start, end, step)
        direction = clip.direction_per_frame(team)[frames][:, None]
        xy = clip.xy[frames][:, cols] * direction[..., None]
        state = possession[frames]
        phases = (
            ("in", state == CODES[team]),
            ("out", (state != CODES[team]) & (state != NONE)),
        )
        for phase, mask in phases:
            sub = xy[mask]
            present = (~np.isnan(sub[..., 0])).sum(axis=0)
            with warnings.catch_warnings():  # a player may be briefly untracked
                warnings.simplefilter("ignore", RuntimeWarning)
                mean = np.nanmean(sub, axis=0) if len(sub) else np.full((len(cols), 2), np.nan)
            for k, c in enumerate(cols):
                if present[k] == 0:
                    continue
                rows.append(
                    {
                        "team": team,
                        "phase": phase,
                        "player_id": clip.players.at[c, "player_id"],
                        "x": float(mean[k, 0]),
                        "y": float(mean[k, 1]),
                        "samples": int(present[k]),
                        "from_minute": round(float(minute[start]), 1),
                        "until_minute": round(float(minute[min(end, clip.n_frames - 1)]), 1),
                    }
                )
    return pd.DataFrame(rows)
