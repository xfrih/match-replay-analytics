"""Frame-by-frame possession reconstructed from the event log.

Rule (a heuristic, not an official possession annotation):
- PASS, SET PIECE, RECOVERY, SHOT and BALL LOST mean the event's team had the ball from the
  event's start frame;
- BALL OUT means nobody has the ball until the next possession event;
- CHALLENGE, FAULT RECEIVED and CARD do not change possession on their own.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .clip import Clip

NONE, HOME, AWAY = 0, 1, 2
CODES = {"home": HOME, "away": AWAY}
POSSESSION_EVENTS = {"PASS", "SET PIECE", "RECOVERY", "SHOT", "BALL LOST"}


def possession_per_frame(events: pd.DataFrame, n_frames: int) -> np.ndarray:
    """(n_frames,) uint8 array: 0 nobody, 1 home, 2 away."""
    state = np.zeros(n_frames, dtype=np.uint8)
    changes: list[tuple[int, int]] = []
    for ev in events.itertuples(index=False):
        if ev.type in POSSESSION_EVENTS:
            changes.append((int(ev.start_frame), CODES[ev.team]))
        elif ev.type == "BALL OUT":
            changes.append((int(ev.start_frame), NONE))
    changes.sort(key=lambda c: c[0])
    for k, (frame, code) in enumerate(changes):
        end = changes[k + 1][0] if k + 1 < len(changes) else n_frames
        state[frame:end] = code
    return state


def possession_share(state: np.ndarray) -> dict[str, float]:
    home = int(np.sum(state == HOME))
    away = int(np.sum(state == AWAY))
    total = max(home + away, 1)
    return {"home": home / total, "away": away / total}


def possession_spells(state: np.ndarray, period: np.ndarray, fps: int) -> pd.DataFrame:
    """Uninterrupted spells of possession: team, start frame, duration in seconds."""
    # A new spell starts whenever the owner or the period changes.
    key = state.astype(np.int16) * 10 + period.astype(np.int16)
    boundaries = np.flatnonzero(np.diff(key)) + 1
    starts = np.concatenate([[0], boundaries])
    ends = np.concatenate([boundaries, [len(state)]])
    rows = [
        {
            "team": "home" if state[s] == HOME else "away",
            "start_frame": int(s),
            "duration_s": (e - s) / fps,
        }
        for s, e in zip(starts, ends)
        if state[s] != NONE
    ]
    return pd.DataFrame(rows, columns=["team", "start_frame", "duration_s"])


def team_in_possession(clip: Clip, state: np.ndarray, team: str) -> np.ndarray:
    return state == CODES[team]
