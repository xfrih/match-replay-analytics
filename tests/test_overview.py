"""Overview metrics (momentum, attacks, set pieces, substitutions, key events), the SoccerTrack
corner rule, the video module's pure helpers and the range-serving dev server."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from match_analytics import overview, soccertrack
from match_analytics.possession import AWAY, HOME, possession_spells
from match_analytics.serve import parse_range

from .conftest import make_events


def pressure_setup(clip):
    """Home has the ball all of half 1: 5 s in the box (x=45), 5 s in the attacking third
    (x=25). Away has it all of half 2 with the ball on halfway."""
    n = clip.n_frames
    poss = np.where(clip.period == 1, HOME, AWAY).astype(np.uint8)
    ball = np.zeros((n, 2))
    ball[:125, 0] = 45.0
    ball[125:250, 0] = 25.0
    return poss, ball


def test_momentum_weights_box_double(clip):
    poss, ball = pressure_setup(clip)
    m = overview.momentum(clip, poss, ball)
    assert list(m["period"]) == [1, 2]
    assert list(m["minute"]) == [0, 45]
    first = m.iloc[0]
    assert first["seconds"] == pytest.approx(10.0)
    assert first["home"] == pytest.approx(5 * 2 + 5 * 1)  # box seconds count twice
    assert first["away"] == 0 and first["net"] == pytest.approx(15.0)
    assert m.iloc[1]["home"] == 0 and m.iloc[1]["away"] == 0  # ball on halfway


def test_ball_zone_follows_attack_direction(clip):
    ball = np.tile([45.0, 0.0], (clip.n_frames, 1))
    home = overview.ball_zone(clip, "home", ball)
    away = overview.ball_zone(clip, "away", ball)
    # home attacks +x in half 1 and -x in half 2; away the opposite
    assert home[0] == overview.BOX and home[300] == overview.OUT
    assert away[0] == overview.OUT and away[300] == overview.BOX


def test_attacks_and_dangerous_attacks(clip):
    poss, ball = pressure_setup(clip)
    ball[250:, 0] = 25.0  # away (attacking +x in half 2) reaches its attacking third only
    spells = possession_spells(poss, clip.period, clip.fps)
    no_shot = clip.events[clip.events["type"] != "SHOT"]
    out = overview.attacks(clip, poss, spells, no_shot, ball)
    assert out["home"] == {"attacks": 1, "dangerous_attacks": 1}  # reached the box
    assert out["away"] == {"attacks": 1, "dangerous_attacks": 0}
    with_shot = overview.attacks(clip, poss, spells, clip.events, ball)
    assert with_shot["away"] == {"attacks": 1, "dangerous_attacks": 1}  # the spell ends in a shot


def test_set_piece_counts():
    ev = make_events(
        [
            {"team": "home", "type": "SET PIECE", "subtype": "CORNER KICK", "start_frame": 1},
            {"team": "home", "type": "SET PIECE", "subtype": "FREE KICK", "start_frame": 2},
            {"team": "away", "type": "CARD", "subtype": "YELLOW", "start_frame": 3},
            {"team": "home", "type": "CARD", "subtype": "RED", "start_frame": 4},
        ]
    )
    out = overview.set_piece_counts(ev)
    assert out["home"] == {"corners": 1, "yellow_cards": 0, "red_cards": 1}
    assert out["away"] == {"corners": 0, "yellow_cards": 1, "red_cards": 0}


def with_substitute(clip):
    """H4 leaves after frame 99; a new home player H5 (#11) comes on at frame 110."""
    xy = np.concatenate([clip.xy, np.full((clip.n_frames, 1, 2), np.nan)], axis=1)
    xy[100:, 4] = np.nan
    xy[110:, 10] = [0.0, 0.0]
    players = pd.concat(
        [
            clip.players,
            pd.DataFrame(
                [
                    {
                        "player_id": "H5",
                        "team": "home",
                        "jersey": 11,
                        "is_gk": False,
                        "is_starter": False,
                    }
                ]
            ),
        ],
        ignore_index=True,
    )
    return replace(clip, xy=xy, players=players)


def test_substitution_pairs_on_and_off(clip):
    subbed = with_substitute(clip)
    subs = overview.substitutions(subbed)
    assert subs == [{"frame": 110, "team": "home", "on": "H5", "off": "H4"}]


def test_playing_both_halves_is_not_a_substitution(clip):
    assert overview.substitutions(clip) == []


def test_key_events_order_score_and_clock(clip):
    rows = overview.key_events(clip, clip.events, [])
    assert [r["kind"] for r in rows] == ["kick_off", "half_time", "kick_off", "goal", "full_time"]
    goal = rows[3]
    assert goal["team"] == "away" and goal["player"] == 7  # A1 wears 7
    assert goal["score"] == {"home": 0, "away": 1}
    assert goal["clock"] == "46'"  # 2 s into the second half
    assert rows[1]["score"] == {"home": 0, "away": 0}
    assert rows[-1]["score"] == {"home": 0, "away": 1}


def test_key_events_list_substitutions(clip):
    subbed = with_substitute(clip)
    rows = overview.key_events(subbed, subbed.events, overview.substitutions(subbed))
    sub = next(r for r in rows if r["kind"] == "substitution")
    assert (sub["player"], sub["player_off"], sub["team"]) == (11, 5, "home")


# --------------------------------------------------------------------------- SoccerTrack corners
def test_corner_inferred_after_out_near_flag():
    n = 100
    period = np.ones(n, dtype=int)
    ball = np.zeros((n, 2))
    ball[20] = [51.0, 32.0]  # home attacks +x in half 1: its corner flag
    ball[50] = [51.0, -32.0]  # away attacks -x: this flag is in its own half
    labels = pd.DataFrame(
        [
            {"period": 1, "team": "left", "player_id": "h1", "frame": 10, "label": "OUT"},
            {"period": 1, "team": "left", "player_id": "h2", "frame": 20, "label": "PASS"},
            {"period": 1, "team": "left", "player_id": "h1", "frame": 30, "label": "PASS"},
            {"period": 1, "team": "right", "player_id": "a1", "frame": 40, "label": "OUT"},
            {"period": 1, "team": "right", "player_id": "a2", "frame": 50, "label": "PASS"},
            {"period": 1, "team": "right", "player_id": "a1", "frame": 60, "label": "DRIVE"},
        ]
    )
    team_of = {"h1": "home", "h2": "home", "a1": "away", "a2": "away"}
    ev = soccertrack.convert_events(
        labels, team_of, period, np.arange(n) / 25, ball, {1: 0}, home_direction={1: 1}
    )
    corners = ev[(ev["type"] == "SET PIECE") & (ev["subtype"] == "CORNER KICK")]
    assert list(corners["start_frame"]) == [20]
    assert list(corners["team"]) == ["home"]
    no_direction = soccertrack.convert_events(
        labels, team_of, period, np.arange(n) / 25, ball, {1: 0}
    )
    assert not (no_direction["subtype"] == "CORNER KICK").any()


# --------------------------------------------------------------------------- video helpers
video = pytest.importorskip("match_analytics.video")


def test_poly_features_terms():
    f = video.poly_features(np.array([[52.5, 34.0], [0.0, 0.0]]), degree=2)
    assert f.shape == (2, 6)  # 1, y, y^2, x, xy, x^2
    assert np.allclose(f[0], 1.0)
    assert np.allclose(f[1], [1, 0, 0, 0, 0, 0])


def test_window_interpolation_and_crop():
    samples = np.array([[100.0, 50.0, 960.0], [200.0, 70.0, 1920.0]])
    assert np.allclose(video.window_at(samples, 0.5), [150.0, 60.0, 1440.0])
    assert np.allclose(video.window_at(samples, 5.0), samples[1])  # clamped at the end
    m = video.crop_matrix(np.array([1000.0, 500.0, 1280.0]), (1280, 720))
    # the window's top-left corner maps to (0, 0) and its centre to the clip centre
    assert np.allclose(m @ [1000 - 640, 500 - 360, 1], [0, 0])
    assert np.allclose(m @ [1000, 500, 1], [640, 360])


def test_match_frame_is_one_to_one():
    pytest.importorskip("scipy")  # the optional `video` extra
    projected = np.array([[0.0, 0.0], [10.0, 0.0], [np.nan, np.nan]])
    detected = np.array([[9.0, 0.0], [1.0, 0.0]])
    p, d, dist = video.match_frame(projected, detected)
    pairs = dict(zip(p.tolist(), d.tolist()))
    assert pairs == {0: 1, 1: 0}
    assert np.allclose(sorted(dist), [1.0, 1.0])


def test_select_highlights_goals_then_closest_chances():
    fps = 25
    period = np.repeat([1, 2], 3000)
    shots = pd.DataFrame(
        {
            "start_frame": [1000, 1100, 2000, 4000, 5000],
            "team": ["home", "away", "home", "away", "home"],
            "goal": [True, False, False, False, False],
            "distance_m": [10.0, 5.0, 8.0, 20.0, 30.0],
            "minute": [0.67, 0.73, 1.33, 0.67, 1.33],
            "jersey": [9, 4, 7, 11, np.nan],
        }
    )
    picked = video.select_highlights(shots, period, fps, chances=2)
    ids = [h.id for h in picked]
    # 1100 overlaps the goal's window, so the next closest chances are 2000 and 4000
    assert ids == ["goal-1000", "chance-2000", "chance-4000"]
    goal = picked[0]
    assert (goal.start, goal.end) == (1000 - 12 * fps, 1000 + 6 * fps)
    assert picked[2].period == 2 and picked[2].start >= 3000  # never crosses half-time


# --------------------------------------------------------------------------- dev server
@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, None),
        ("bytes=0-99", (0, 99)),
        ("bytes=100-", (100, 999)),
        ("bytes=-200", (800, 999)),
        ("bytes=900-5000", (900, 999)),
        ("items=0-5", None),
    ],
)
def test_parse_range(header, expected):
    assert parse_range(header, 1000) == expected


def test_parse_range_unsatisfiable():
    with pytest.raises(ValueError):
        parse_range("bytes=1000-", 1000)


def test_parse_stream_start():
    first_half = (
        "  Duration: 00:45:05.98, start: 0.021000, bitrate: 9892 kb/s\n"
        "  Stream #0:0[0x1](und): Video: h264 (High), yuv420p(progressive), 4096x1080, 25 fps, "
        "90k tbn, start 1.000000 (default)\n"
        "  Stream #0:1[0x2](und): Audio: aac (LC), 48000 Hz, mono, start 0.021000 (default)\n"
    )
    second_half = (
        "  Stream #0:0[0x1](und): Video: h264 (High), 4096x1080, 25 fps, 90k tbn (default)\n"
    )
    assert video.parse_stream_start(first_half) == 1.0  # not the container's or audio's start
    assert video.parse_stream_start(second_half) == 0.0
    assert video.parse_stream_start("no streams") == 0.0
