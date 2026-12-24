"""SoccerTrack v2 importer on a tiny synthetic match written in the dataset's file formats.

Two halves of 100 frames. Players stand still; the ball travels in a straight line from one
labelled player to the next and touches each one exactly at a labelled frame, so event locations,
pass outcomes and the label-to-tracking offset can all be computed by hand.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from match_analytics import soccertrack as st
from match_analytics.analysis import analyse
from match_analytics.export import export_game, write_index
from match_analytics.insights import generate

FRAMES = 100
OFFSETS = {1: 5, 2: 0}  # label frame + offset = frame index within the half
# id: (team, jersey, position, normalised (x, y) in the first half)
PLAYERS = {
    "h_gk": ("9701", 1, "GK", (0.05, 0.50)),
    "h1": ("9701", 2, "CB", (0.20, 0.30)),
    "h2": ("9701", 3, "CB", (0.20, 0.70)),
    "h3": ("9701", 4, "CM", (0.35, 0.40)),
    "h4": ("9701", 5, "CM", (0.35, 0.60)),
    "h5": ("9701", 9, "CF", (0.45, 0.50)),
    "a_gk": ("9834", 30, "GK", (0.95, 0.50)),
    "a1": ("9834", 6, "CB", (0.80, 0.30)),
    "a2": ("9834", 7, "CB", (0.80, 0.70)),
    "a3": ("9834", 8, "CM", (0.65, 0.40)),
    "a4": ("9834", 10, "CM", (0.65, 0.60)),
    "a5": ("9834", 11, "CF", (0.55, 0.50)),
    "a6": ("9834", 12, "CF", (0.55, 0.45)),  # replaces a5 at half-time
}
# (label, side, player) every 10 frames from frame 10. Sides: home is "left" in half 1 only.
LABELS = {
    1: [
        ("PASS", "left", "h4"),
        ("DRIVE", "left", "h5"),  # completes h4 -> h5
        ("PASS", "left", "h5"),
        ("PASS", "right", "a2"),  # h5's pass intercepted by a2
        ("SHOT", "right", "a3"),  # a2 -> a3 complete, then a shot
        ("OUT", "right", "h1"),  # side says away, player is home: player dropped
        ("THROW IN", "left", "h2"),
        ("GOAL", "left", "h5"),  # throw-in reaches h5, who scores
    ],
    2: [
        ("PASS", "left", "a6"),
        ("PLAYER SUCCESSFUL TACKLE", "right", "h3"),  # a6's pass lost to a tackle
        ("CROSS", "right", "h3"),
        ("BALL PLAYER BLOCK", "left", "a1"),  # cross blocked
        ("HIGH PASS", "left", "a1"),
        ("OUT", "left", "a1"),  # high pass out of play
        ("FREE KICK", "right", "h1"),
        ("HEADER", "right", "h5"),  # free kick reaches h5
    ],
}
STATUS = {1: ["HOME"] * 35 + ["AWAY"] * 30 + ["BALLOUT"] * 10 + ["HOME"] * 25, 2: ["NEUTRAL"] * 100}


def _pos(pid: str, period: int) -> tuple[float, float]:
    x, y = PLAYERS[pid][3]
    return (x, y) if period == 1 else (1 - x, 1 - y)


def _on_pitch(pid: str, period: int) -> bool:
    return not ((pid == "a5" and period == 2) or (pid == "a6" and period == 1))


def _ball(period: int) -> np.ndarray:
    touches = [(10 * (k + 1), _pos(p, period)) for k, (_, _, p) in enumerate(LABELS[period])]
    frames = [f for f, _ in touches]
    xs = np.interp(np.arange(FRAMES), frames, [p[0] for _, p in touches])
    ys = np.interp(np.arange(FRAMES), frames, [p[1] for _, p in touches])
    return np.column_stack([xs, ys])


@pytest.fixture(scope="module")
def match_dir(tmp_path_factory):
    folder = tmp_path_factory.mktemp("soccertrack") / "999"
    folder.mkdir()
    players = "\n".join(
        f'    <player id="{pid}" name="" nameEn="" shirtNumber="{j}" position="{pos}" '
        f'teamId="{team}"/>'
        for pid, (team, j, pos, _) in PLAYERS.items()
    )
    (folder / "999_tracker_box_metadata.xml").write_text(
        f"""<?xml version='1.0' encoding='UTF-8'?>
<metadata>
  <match matchId="999" matchDatetimeLocal="2023-11-25 10:00:00+09:00"/>
  <pitch width="105" height="68"/>
  <teams>
    <team id="9701" name="T" nameEn="University of Testing" side="home"/>
    <team id="9834" name="T - B" nameEn="University of Testing - B" side="away"/>
  </teams>
  <players>
{players}
  </players>
  <activePlayers>
    <chunk period="FIRST_HALF" matchTime="0"><player playerId="h1" teamId="9701"/></chunk>
  </activePlayers>
</metadata>
""",
        encoding="utf-8",
    )
    lines = ["<data>"]
    for period, name, t0 in ((1, "FIRST_HALF", 0), (2, "SECOND_HALF", 2_700_000)):
        ball = _ball(period)
        for i in range(FRAMES):
            lines.append(
                f'  <frame matchTime="{t0 + 40 * i}" frameNumber="{251 + i}" eventPeriod="{name}" '
                f'ballStatus="{STATUS[period][i]}">'
            )
            for pid in PLAYERS:
                if _on_pitch(pid, period):
                    x, y = _pos(pid, period)
                    lines.append(f'    <player playerId="{pid}" loc="[{x}, {y}]" speed="2.5"/>')
            lines.append(
                f'    <ball playerId="ball" loc="[{ball[i, 0]}, {ball[i, 1]}]" speed="NA"/>'
            )
            lines.append("  </frame>")
    lines.append("</data>")
    (folder / "999_tracker_box_data.xml").write_text("\n".join(lines), encoding="utf-8")
    actions = [
        {
            "gameTime": f"{period} - 0:00",
            "label": label,
            "position": "0",
            "frame": 10 * (k + 1) - OFFSETS[period],
            "team": side,
            "player_id": pid,
        }
        for period, labels in LABELS.items()
        for k, (label, side, pid) in enumerate(labels)
    ]
    (folder / "999_12_class_events.json").write_text(
        json.dumps({"match_id": "999", "fps": 25.0, "actions": actions}), encoding="utf-8"
    )
    return folder


@pytest.fixture(scope="module")
def clip(match_dir):
    return st.load_match("999", match_dir)


def _metres(x, y):
    return (x - 0.5) * 105, -(y - 0.5) * 68


def test_find_matches(match_dir):
    assert st.find_matches(match_dir.parent) == ["999"]


def test_players_and_geometry(clip):
    p = clip.players
    assert clip.n_frames == 2 * FRAMES and clip.periods == [1, 2]
    assert p["team"].tolist() == ["home"] * 6 + ["away"] * 7
    assert p.loc[p["is_gk"], "jersey"].tolist() == [1, 30]
    sub = p.index[p["player_id"] == "a6"][0]
    assert not p.at[sub, "is_starter"] and p.at[sub, "position"] == "CF"
    assert np.isnan(clip.xy[0, sub, 0]) and not np.isnan(clip.xy[FRAMES, sub, 0])
    gk = p.index[p["player_id"] == "h_gk"][0]
    np.testing.assert_allclose(clip.xy[0, gk], _metres(0.05, 0.5))
    assert clip.home_direction == {1: 1, 2: -1}  # home keeper on the left, then the right
    assert clip.team_names == {"home": "Testing", "away": "Testing B"}
    assert clip.full_name("away") == "University of Testing B"


def test_provider_channels(clip):
    assert clip.possession[0] == 1 and clip.possession[40] == 2 and clip.possession[70] == 0
    assert (clip.possession[FRAMES:] == 0).all()  # NEUTRAL counts for nobody
    present = ~np.isnan(clip.xy[..., 0])
    assert (clip.speed[present] == 2.5).all() and np.isnan(clip.speed[~present]).all()


def test_event_offset_is_recovered(clip):
    assert clip.source["event_offsets"] == OFFSETS


def _row(ev, kind, period, player=None, sub=None):
    m = (ev["type"] == kind) & (ev["period"] == period)
    if player is not None:
        m &= ev["from_player"] == player
    if sub is not None:
        m &= ev["subtype"] == sub
    rows = ev[m]
    assert len(rows) == 1, (kind, period, player, sub, len(rows))
    return rows.iloc[0]


def test_pass_outcomes_first_half(clip):
    ev = clip.events
    first = _row(ev, "PASS", 1, "h4")
    assert first["to_player"] == "h5" and first["team"] == "home"
    assert first["start_frame"] == 10 and first["end_frame"] == 20
    np.testing.assert_allclose([first["start_x"], first["start_y"]], _metres(0.35, 0.60))
    np.testing.assert_allclose([first["end_x"], first["end_y"]], _metres(0.45, 0.50))
    assert _row(ev, "BALL LOST", 1, "h5", "INTERCEPTION")["start_frame"] == 30
    assert _row(ev, "RECOVERY", 1, "a2", "INTERCEPTION")["team"] == "away"
    assert _row(ev, "PASS", 1, "a2")["to_player"] == "a3"
    assert _row(ev, "SHOT", 1, "a3")["subtype"] == ""
    out = _row(ev, "BALL OUT", 1)
    assert out["team"] == "away" and out["from_player"] == ""  # mismatched player dropped
    assert _row(ev, "SET PIECE", 1, "h2")["subtype"] == "THROW IN"
    assert _row(ev, "PASS", 1, "h2", "THROW IN")["to_player"] == "h5"
    assert _row(ev, "SHOT", 1, "h5")["subtype"] == "GOAL"
    assert _row(ev, "CARRY", 1, "h5")["team"] == "home"


def test_pass_outcomes_second_half(clip):
    ev = clip.events
    assert _row(ev, "BALL LOST", 2, "a6", "INTERCEPTION")["team"] == "away"  # sides swapped
    assert _row(ev, "RECOVERY", 2, "h3", "TACKLE")["team"] == "home"
    assert not (
        (ev["period"] == 2) & (ev["subtype"] == "INTERCEPTION") & (ev["type"] == "RECOVERY")
    ).any()
    assert _row(ev, "BALL LOST", 2, "h3", "CROSS-BLOCKED")["team"] == "home"
    assert _row(ev, "BLOCK", 2, "a1")["team"] == "away"
    assert _row(ev, "BALL LOST", 2, "a1", "HIGH-OUT")["team"] == "away"
    assert _row(ev, "PASS", 2, "h1", "FREE KICK")["to_player"] == "h5"
    assert _row(ev, "HEADER", 2, "h5")["team"] == "home"


def test_analysis_and_export(clip, tmp_path):
    a = analyse(clip)
    assert (a.team["home"]["goals"], a.team["away"]["goals"]) == (1, 0)
    assert np.isnan(a.team["home"]["shots_on_target"])  # not labelled, not zero
    assert a.team["home"]["possession"] == pytest.approx(60 / 90)  # provider status
    assert a.team["home"]["passes"] == 3 and a.team["home"]["pass_attempts"] == 5
    assert not any(f["title"] == "Half-time changes" for f in generate(a))  # one change only
    out = export_game(
        a, tmp_path, "University of Testing vs University of Testing B", short="T v TB"
    )
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    assert meta["teams"]["away"] == {"name": "Testing B", "full_name": "University of Testing B"}
    assert "shots_on_target" in meta["missing_metrics"]
    assert "CC BY 4.0" in (out / "SOURCE.txt").read_text(encoding="utf-8")
    games = write_index(tmp_path)
    assert games[0]["id"] == "soccertrack-999" and games[0]["short_label"] == "T v TB"


COMMITTED = Path(__file__).resolve().parents[1] / "web" / "data" / "soccertrack-117093"
DATA_KEYED = {"heatmaps.players"}  # keyed by player id: compare one value's shape only


def _paths(obj, prefix: str = "") -> set[str]:
    """Every key path in a JSON document, lists collapsed to `[]`. An empty list is recorded as
    `path[]?`: its records' layout is unknown, which is a property of the data, not the format."""
    if isinstance(obj, dict):
        if prefix in DATA_KEYED:
            obj = {"*": next(iter(obj.values()))} if obj else {}
        out = set()
        for key, value in obj.items():
            path = f"{prefix}.{key}" if prefix else key
            out |= {path} | _paths(value, path)
        return out
    if isinstance(obj, list):
        if not obj:
            return {prefix + "[]?"}
        return set().union(*(_paths(v, prefix + "[]") for v in obj if isinstance(v, dict)))
    return set()


def _layout(a, b) -> tuple[set[str], set[str]]:
    """Key paths of two documents, minus whatever sits under a list that is empty in either."""
    pa, pb = _paths(a), _paths(b)
    unknown = {p[:-1] for p in pa | pb if p.endswith("[]?")}

    def known(paths):
        return {p for p in paths if not p.endswith("?") and not p.startswith(tuple(unknown))}

    return known(pa), known(pb)


@pytest.mark.skipif(not COMMITTED.exists(), reason="no committed SoccerTrack export")
def test_committed_export_is_current(clip, tmp_path):
    """CI cannot rebuild the committed SoccerTrack export (its raw files are gated), so it must
    match what the current exporter writes. On failure: rebuild it with the raw files present."""
    fresh = export_game(analyse(clip), tmp_path, "Fresh", short="Fresh")
    for name in ("meta.json", "stats.json"):
        old = json.loads((COMMITTED / name).read_text(encoding="utf-8"))
        new = json.loads((fresh / name).read_text(encoding="utf-8"))
        layout_old, layout_new = _layout(old, new)
        assert layout_old == layout_new, f"{name} layout changed: rebuild the export"
    meta = json.loads((COMMITTED / "meta.json").read_text(encoding="utf-8"))
    stats = json.loads((COMMITTED / "stats.json").read_text(encoding="utf-8"))
    for key in ("name", "url", "license", "citation", "method"):
        assert meta["source"][key] == st.SOURCE[key], f"source.{key} changed: rebuild the export"
    assert meta["missing_metrics"] == list(st.MISSING_METRICS)
    fresh_stats = json.loads((fresh / "stats.json").read_text(encoding="utf-8"))
    assert stats["definitions"] == fresh_stats["definitions"], "config thresholds changed: rebuild"
    frames, players = meta["n_frames"], meta["n_players"]
    assert (COMMITTED / "tracking.bin").stat().st_size == frames * (players + 1) * 2 * 2
    assert (COMMITTED / "speed.bin").stat().st_size == frames * players
    assert (COMMITTED / "possession.bin").stat().st_size == frames


@pytest.mark.skipif(not COMMITTED.exists(), reason="no committed SoccerTrack export")
def test_committed_index_is_current(tmp_path):
    """GitHub Pages publishes web/data/games.json as committed, so it must index every export."""
    data = COMMITTED.parent
    for meta in data.glob("*/meta.json"):
        dst = tmp_path / meta.parent.name
        dst.mkdir()
        (dst / "meta.json").write_bytes(meta.read_bytes())
        if (meta.parent / "video.json").exists():
            (dst / "video.json").write_text("{}", encoding="utf-8")
    fresh = write_index(tmp_path)
    assert json.loads((data / "games.json").read_text(encoding="utf-8")) == fresh
