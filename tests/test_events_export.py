import json

import numpy as np
import pandas as pd
import pytest

from match_analytics import events, export, possession
from match_analytics.analysis import analyse, timeline_bins

from .conftest import make_events


def test_attack_coords_flip_with_period(clip):
    ev = events.with_attack_coords(clip)
    shot = ev[ev["type"] == "SHOT"].iloc[0]
    # Away attacks -x in period 1 and +x in period 2, so in period 2 nothing flips.
    assert shot["start_xa"] == -40
    pass_ = ev[ev["type"] == "PASS"].iloc[0]
    assert pass_["end_xa"] - pass_["start_xa"] == 15  # home attacks +x in period 1


def test_failed_pass_classification():
    ev = make_events(
        [
            {"team": "home", "type": "BALL LOST", "subtype": "INTERCEPTION", "start_frame": 0},
            {"team": "home", "type": "BALL LOST", "subtype": "THEFT", "start_frame": 1},
            {"team": "home", "type": "BALL LOST", "subtype": "FORCED-END HALF", "start_frame": 2},
            {"team": "home", "type": "PASS", "start_frame": 3},
        ]
    )
    assert events.is_failed_pass(ev).tolist() == [True, False, False, False]


def test_goal_detection():
    assert events.is_goal("ON TARGET-GOAL")
    assert events.is_goal("HEAD-ON TARGET-GOAL")
    assert not events.is_goal("ON TARGET-SAVED")


def test_player_event_stats(clip):
    stats = events.player_event_stats(clip, events.with_attack_coords(clip)).set_index("player_id")
    assert stats.loc["H1", "passes"] == 1
    assert stats.loc["H1", "progressive_passes"] == 1  # 15 m forward
    assert stats.loc["H2", "passes_received"] == 1
    assert stats.loc["A1", "goals"] == 1


def test_timeline_bins_put_stoppage_time_in_last_bin(clip):
    bins = timeline_bins(clip, bin_minutes=5)
    assert set(bins[clip.period == 1]) == {0}
    assert set(bins[clip.period == 2]) == {9}


def test_position_encoding_round_trip():
    xy = np.array([[[12.34, -5.0], [np.nan, np.nan]]])
    raw = export.encode_positions(xy)
    assert raw.dtype == np.dtype("<i2")
    back = export.decode_positions(raw)
    assert back[0, 0, 0] == pytest.approx(12.3)
    assert np.isnan(back[0, 1]).all()


def test_speed_encoding():
    q = export.encode_speed(np.array([0.0, 7.0, 50.0, np.nan]))
    assert q.tolist() == [0, 140, 254, 255]


def test_full_export(clip, tmp_path):
    a = analyse(clip)
    game_dir = export.export_game(a, tmp_path, "Synthetic", step=5)
    meta = json.loads((game_dir / "meta.json").read_text(encoding="utf-8"))
    stats = json.loads((game_dir / "stats.json").read_text(encoding="utf-8"))
    n = meta["n_frames"]
    assert n == 100
    track = np.fromfile(game_dir / "tracking.bin", dtype="<i2")
    assert track.size == n * (meta["n_players"] + 1) * 2
    assert np.fromfile(game_dir / "possession.bin", dtype=np.uint8).size == n
    assert meta["score"] == {"home": 0, "away": 1}
    assert {p["player_id"] for p in stats["players"]} == set(clip.players["player_id"])
    assert len(stats["insights"]) >= 5
    assert stats["team"]["home"]["possession"] == pytest.approx(
        possession.possession_share(a.possession)["home"], abs=1e-3
    )


def test_json_clean_handles_nan():
    out = export._clean({"a": float("nan"), "b": np.int64(3), "c": [np.float32(1.5)]})
    assert out == {"a": None, "b": 3, "c": [1.5]}


def test_lineup_window_picks_longest_stable_stretch(clip):
    # H4 is substituted off at frame 100 and H5 comes on: windows [0,100) and [100,500).
    xy = np.concatenate([clip.xy, clip.xy[:, 4:5]], axis=1)
    xy[100:, 4] = np.nan
    xy[:100, 10] = np.nan
    extra = {"player_id": "H5", "team": "home", "jersey": 99, "is_gk": False, "is_starter": False}
    players = pd.concat([clip.players, pd.DataFrame([extra])], ignore_index=True)
    sub_clip = type(clip)(**{**clip.__dict__, "xy": xy, "players": players})
    start, end, cols = events.lineup_window(sub_clip, "home")
    assert (start, end) == (100, 500)
    assert 10 in cols and 4 not in cols
