"""A tiny synthetic match whose correct answers can be worked out by hand."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from match_analytics.clip import Clip

EVENT_COLUMNS = [
    "team",
    "type",
    "subtype",
    "period",
    "start_frame",
    "end_frame",
    "start_time",
    "end_time",
    "from_player",
    "to_player",
    "start_x",
    "start_y",
    "end_x",
    "end_y",
]


def make_events(rows: list[dict]) -> pd.DataFrame:
    base = {
        "subtype": "",
        "period": 1,
        "end_frame": None,
        "start_time": 0.0,
        "end_time": 0.0,
        "from_player": "",
        "to_player": "",
        "start_x": 0.0,
        "start_y": 0.0,
        "end_x": 0.0,
        "end_y": 0.0,
    }
    out = []
    for r in rows:
        row = {**base, **r}
        if row["end_frame"] is None:
            row["end_frame"] = row["start_frame"]
        out.append(row)
    return pd.DataFrame(out, columns=EVENT_COLUMNS)


@pytest.fixture
def clip() -> Clip:
    """2 periods x 250 frames (10 s each at 25 Hz), 5 players a side (1 GK + 4 outfield).

    Home attacks +x in period 1 and -x in period 2. Home player H1 runs at a constant
    8 m/s along +x for the whole first half and stands still in the second.
    """
    fps, per_half = 25, 250
    n = 2 * per_half
    period = np.repeat([1, 2], per_half)
    time_s = np.arange(n) / fps
    ids = ["H0", "H1", "H2", "H3", "H4", "A0", "A1", "A2", "A3", "A4"]
    teams = ["home"] * 5 + ["away"] * 5
    players = pd.DataFrame(
        {
            "player_id": ids,
            "team": teams,
            "jersey": range(1, 11),
            "is_gk": [True, False, False, False, False] * 2,
            "is_starter": True,
        }
    )

    base_home = np.array([[-50, 0], [-20, -10], [-20, 10], [-10, -20], [-10, 20]], float)
    base_away = -base_home
    xy = np.zeros((n, 10, 2))
    for f in range(n):
        sign = 1 if period[f] == 1 else -1  # teams swap ends at half-time
        xy[f, :5] = base_home * sign
        xy[f, 5:] = base_away * sign
    # H1 runs 8 m/s along +x during the first half.
    xy[:per_half, 1, 0] = -40 + 8.0 * np.arange(per_half) / fps
    ball = np.zeros((n, 2))
    events = make_events(
        [
            {"team": "home", "type": "SET PIECE", "subtype": "KICK OFF", "start_frame": 0},
            {
                "team": "home",
                "type": "PASS",
                "start_frame": 0,
                "end_frame": 10,
                "from_player": "H1",
                "to_player": "H2",
                "start_x": -20,
                "end_x": -5,
            },
            {"team": "home", "type": "BALL LOST", "subtype": "INTERCEPTION", "start_frame": 100},
            {"team": "away", "type": "RECOVERY", "subtype": "INTERCEPTION", "start_frame": 101},
            {"team": "away", "type": "BALL OUT", "start_frame": 200},
            {
                "team": "away",
                "type": "SET PIECE",
                "subtype": "KICK OFF",
                "period": 2,
                "start_frame": 250,
            },
            {
                "team": "away",
                "type": "SHOT",
                "subtype": "ON TARGET-GOAL",
                "period": 2,
                "start_frame": 300,
                "from_player": "A1",
                "start_x": -40,
                "start_y": 0,
            },
        ]
    )
    return Clip(
        game_id="synthetic",
        fps=fps,
        period=period,
        time_s=time_s,
        players=players,
        xy=xy,
        ball=ball,
        events=events,
        home_direction={1: 1, 2: -1},
    )
