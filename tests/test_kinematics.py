import numpy as np
import pytest

from match_analytics import kinematics


def test_constant_speed_is_recovered(clip):
    spd = kinematics.speed(kinematics.velocities(clip.xy, clip.period, clip.fps))
    first_half = spd[20:230, 1]  # away from the edges of the smoothing window
    assert np.allclose(first_half, 8.0, atol=1e-6)
    assert np.allclose(spd[300:480, 1], 0.0, atol=1e-6)


def test_velocity_never_crosses_half_time(clip):
    # H1 jumps from x=+40 to x=+20 between the halves: that is not running.
    spd = kinematics.speed(kinematics.velocities(clip.xy, clip.period, clip.fps))
    assert np.nanmax(spd[250:260, 1]) < 1e-6


def test_glitches_above_max_speed_are_dropped():
    xy = np.zeros((50, 1, 2))
    xy[25:, 0, 0] = 5.0  # a 5 m teleport in one frame = 125 m/s
    spd = kinematics.speed(kinematics.velocities(xy, np.ones(50, int), fps=25))
    assert np.nanmax(spd) < 1e-6


def test_count_runs():
    mask = np.array([1, 1, 1, 0, 1, 0, 1, 1, 1, 1], bool)
    assert kinematics.count_runs(mask, 3) == 2
    assert kinematics.count_runs(mask, 4) == 1
    assert kinematics.count_runs(np.array([], bool), 1) == 0


def test_sustained_top_speed_ignores_spikes():
    s = np.full(100, 5.0)
    s[50] = 11.0  # single-frame spike
    assert kinematics.sustained_top_speed(s, fps=25, duration=0.5) == pytest.approx(5.0)


def test_physical_summary(clip):
    spd = kinematics.speed(kinematics.velocities(clip.xy, clip.period, clip.fps))
    summary = kinematics.player_physical_summary(clip, spd).set_index("player_id")
    h1 = summary.loc["H1"]
    # 10 s at 8 m/s ~ 80 m (the first sample has no velocity: one frame less)
    assert h1["distance_m"] == pytest.approx(80.0, abs=1.0)
    assert h1["sprints"] == 1  # one continuous effort above 7 m/s
    assert h1["top_speed_kmh"] == pytest.approx(28.8, abs=0.1)
    assert h1["dist_sprint_m"] == pytest.approx(h1["distance_m"], abs=1.0)
    assert summary.loc["H2", "distance_m"] == pytest.approx(0.0)
    assert h1["minutes"] == pytest.approx(500 / 25 / 60)
