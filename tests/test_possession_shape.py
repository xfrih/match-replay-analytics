import numpy as np
import pytest

from match_analytics import possession, shape


def test_possession_per_frame(clip):
    state = possession.possession_per_frame(clip.events, clip.n_frames)
    assert (state[:100] == possession.HOME).all()
    assert (state[100] == possession.HOME).all()  # BALL LOST: home still had it
    assert (state[101:200] == possession.AWAY).all()
    assert (state[200:250] == possession.NONE).all()  # ball out until the kick-off
    assert (state[250:] == possession.AWAY).all()


def test_possession_share_ignores_dead_ball(clip):
    state = possession.possession_per_frame(clip.events, clip.n_frames)
    share = possession.possession_share(state)
    assert share["home"] == pytest.approx(101 / 450)
    assert share["home"] + share["away"] == pytest.approx(1.0)


def test_possession_spells_split_at_half_time(clip):
    state = possession.possession_per_frame(clip.events, clip.n_frames)
    spells = possession.possession_spells(state, clip.period, clip.fps)
    assert list(spells["team"]) == ["home", "away", "away"]
    assert spells["duration_s"].iloc[0] == pytest.approx(101 / 25)


def test_hull_area_square_and_degenerate():
    square = np.array([[0, 0], [10, 0], [10, 10], [0, 10], [5, 5]], float)
    assert shape.hull_area(square) == pytest.approx(100.0)
    assert shape.hull_area(np.array([[0, 0], [1, 1], [2, 2]], float)) == 0.0
    assert shape.hull_area(np.array([[0, 0], [1, 1]], float)) == 0.0


def test_shape_metrics_rectangle():
    pts = np.array([[[-20, -10], [-20, 10], [-10, -20], [-10, 20]]], float)
    m = shape.shape_metrics(pts).iloc[0]
    assert m["width"] == 40
    assert m["depth"] == 10
    assert m["def_line_m"] == pytest.approx(-15 + 52.5)
    assert m["area"] == pytest.approx(0.5 * (40 + 20) * 10)  # trapezoid


def test_shape_is_direction_invariant(clip):
    """Teams swap ends at half-time, but their shape metrics must not change."""
    state = possession.possession_per_frame(clip.events, clip.n_frames)
    ts = shape.team_shape_timeseries(clip, state, step=25)
    away = ts[ts["team"] == "away"]  # away only swaps ends, nobody moves
    assert away["def_line_m"].nunique() == 1
    assert away["area"].nunique() == 1
    assert away.loc[away["frame"] == 0, "def_line_m"].iloc[0] == pytest.approx(-15 + 52.5)
