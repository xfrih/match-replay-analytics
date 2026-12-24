"""Speed, distance, speed zones and sprints from tracking positions."""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import config
from .clip import Clip


def velocities(
    xy: np.ndarray,
    period: np.ndarray,
    fps: int = config.FPS,
    max_speed: float = config.MAX_PLAUSIBLE_SPEED,
    window: int = config.SMOOTHING_WINDOW,
) -> np.ndarray:
    """Smoothed velocity (m/s) for every frame and player, shape (n_frames, n_players, 2).

    1. finite differences between consecutive frames (never across the half-time break),
    2. samples faster than `max_speed` are treated as tracking glitches and set to NaN,
    3. a centred rolling mean of `window` frames removes jitter.
    """
    n, p, _ = xy.shape
    vel = np.full((n, p, 2), np.nan)
    for per in np.unique(period):
        idx = np.flatnonzero(period == per)
        seg = xy[idx]
        raw = np.full_like(seg, np.nan)
        raw[1:] = (seg[1:] - seg[:-1]) * fps
        speed = np.hypot(raw[..., 0], raw[..., 1])
        raw[speed > max_speed] = np.nan
        for axis in (0, 1):
            frame = pd.DataFrame(raw[..., axis])
            smooth = frame.rolling(window, center=True, min_periods=max(1, window // 2)).mean()
            out = smooth.to_numpy(copy=True)
            out[np.isnan(seg[..., axis])] = np.nan  # never invent speed for an absent player
            vel[idx, :, axis] = out
    return vel


def speed(vel: np.ndarray) -> np.ndarray:
    return np.hypot(vel[..., 0], vel[..., 1])


def count_runs(mask: np.ndarray, min_length: int) -> int:
    """Number of contiguous True runs at least `min_length` long in a 1-D boolean array."""
    if mask.size == 0:
        return 0
    padded = np.concatenate([[False], mask, [False]]).astype(np.int8)
    edges = np.diff(padded)
    starts = np.flatnonzero(edges == 1)
    ends = np.flatnonzero(edges == -1)
    return int(np.sum((ends - starts) >= min_length))


def sustained_top_speed(
    s: np.ndarray, fps: int = config.FPS, duration: float = config.TOP_SPEED_MIN_DURATION
) -> float:
    """Highest speed held for at least `duration` seconds (the rolling minimum's maximum).

    A plain max picks up single-frame tracking glitches (40+ km/h); requiring the speed to be
    sustained keeps only real efforts.
    """
    window = max(1, int(round(duration * fps)))
    held = pd.Series(s).rolling(window, min_periods=window).min()
    top = held.max()
    return float(top) if np.isfinite(top) else 0.0


def player_physical_summary(clip: Clip, spd: np.ndarray) -> pd.DataFrame:
    """One row per player: minutes, distance, distance per zone, top speed, sprints."""
    dt = 1.0 / clip.fps
    sprint_frames = int(round(config.SPRINT_MIN_DURATION * clip.fps))
    rows = []
    for i, player in clip.players.iterrows():
        on_pitch = ~np.isnan(clip.xy[:, i, 0])
        s = spd[:, i]
        valid = ~np.isnan(s)
        row = {
            "player_id": player["player_id"],
            "minutes": on_pitch.sum() * dt / 60.0,
            "distance_m": float(np.nansum(s) * dt),
            "top_speed_kmh": sustained_top_speed(s, clip.fps) * 3.6,
        }
        for label, lo, hi in config.SPEED_ZONES:
            in_zone = valid & (s >= lo) & (s < hi)
            row[f"dist_{label}_m"] = float(s[in_zone].sum() * dt)
        sprinting = np.nan_to_num(s, nan=0.0) >= config.SPRINT_SPEED
        sprints = 0
        for per in clip.periods:  # a sprint never spans half-time
            sprints += count_runs(sprinting[clip.period == per], sprint_frames)
        row["sprints"] = sprints
        row["hsr_m"] = row["dist_hsr_m"] + row["dist_sprint_m"]
        rows.append(row)
    out = pd.DataFrame(rows)
    out["distance_per90_m"] = np.where(
        out["minutes"] > 0, out["distance_m"] / out["minutes"].clip(lower=1e-9) * 90, 0.0
    )
    return out
