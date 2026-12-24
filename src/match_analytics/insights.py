"""Turns a `MatchAnalysis` into a handful of plain-language findings, each backed by numbers.

Every sentence is generated from the data, so it stays true when the data or a metric
definition changes. Each finding carries a `metric` tag the dashboard uses to link to the
chart that supports it.
"""

from __future__ import annotations

import numpy as np

from . import config
from .analysis import MatchAnalysis
from .clip import TEAMS, Clip, other
from .possession import CODES, NONE


def _pct(x: float) -> str:
    return f"{x * 100:.0f}%"


def _names(a: MatchAnalysis) -> dict[str, str]:
    return a.clip.team_names


def _jersey(a: MatchAnalysis, player_id: str) -> str:
    row = a.players.loc[a.players["player_id"] == player_id].iloc[0]
    return f"#{int(row['jersey'])} ({_names(a)[row['team']]})"


def result_vs_control(a: MatchAnalysis) -> dict:
    t, names = a.team, _names(a)
    gh, ga = t["home"]["goals"], t["away"]["goals"]
    lead = max(TEAMS, key=lambda k: t[k]["possession"])
    sh = max(TEAMS, key=lambda k: t[k]["shots"])
    shots = f"{t[sh]['shots']} to {t[other(sh)]['shots']}"
    if not np.isnan(t[sh]["shots_on_target"]):
        shots += f" ({t[sh]['shots_on_target']} vs {t[other(sh)]['shots_on_target']} on target)"
    score = f"{names['home']} {gh}–{ga} {names['away']}."
    if t[sh]["shots"] == t[other(sh)]["shots"]:
        text = (
            f"{score} {names[lead]} had {_pct(t[lead]['possession'])} of the ball; both "
            f"teams shot {t[sh]['shots']} times."
        )
    elif sh == lead:
        text = (
            f"{score} {names[lead]} had {_pct(t[lead]['possession'])} of the "
            f"ball and out-shot {names[other(lead)]} {shots}."
        )
    else:
        text = (
            f"{score} {names[lead]} had {_pct(t[lead]['possession'])} of the "
            f"ball, but {names[sh]} out-shot it {shots}."
        )
    return {"title": "Result and control", "text": text, "metric": "overview"}


def shape_compression(a: MatchAnalysis) -> dict:
    sp, names = a.shape_phase, _names(a)
    parts = []
    for team in TEAMS:
        area_in, area_out = sp.loc[(team, "in"), "area"], sp.loc[(team, "out"), "area"]
        line_out = sp.loc[(team, "out"), "def_line_m"]
        parts.append(
            f"{names[team]} shrinks from {area_in:,.0f} m² to {area_out:,.0f} m² "
            f"({(area_out / area_in - 1) * 100:+.0f}%) and holds its back four "
            f"{line_out:.0f} m from goal"
        )
    deeper = min(TEAMS, key=lambda k: sp.loc[(k, "out"), "def_line_m"])
    gap = abs(sp.loc[("home", "out"), "def_line_m"] - sp.loc[("away", "out"), "def_line_m"])
    text = (
        f"Out of possession both teams compact. {parts[0]}; {parts[1]}. "
        f"{names[deeper]} defends {gap:.1f} m deeper."
    )
    return {"title": "Compact without the ball", "text": text, "metric": "shape"}


def pressing(a: MatchAnalysis) -> dict:
    t, names = a.team, _names(a)
    harder = min(TEAMS, key=lambda k: t[k]["ppda"])
    text = (
        f"{names[harder]} pressed more aggressively: it allowed {t[harder]['ppda']:.1f} "
        f"passes per defensive action in the opponent's build-up zone, against "
        f"{t[other(harder)]['ppda']:.1f} for {names[other(harder)]} (lower = more intense). "
        f"{names[harder]} also recovered the ball {t[harder]['recoveries']} times."
    )
    return {"title": "Pressing intensity (PPDA)", "text": text, "metric": "overview"}


def workload(a: MatchAnalysis) -> dict:
    # Per-90 rates are noisy for short appearances: only players with >= 2/3 of the match.
    min_minutes = a.players["minutes"].max() * 2 / 3
    outfield = a.players[~a.players["is_gk"] & (a.players["minutes"] >= min_minutes)]
    runner = outfield.sort_values("distance_per90_m", ascending=False).iloc[0]
    sprinter = outfield.sort_values("sprints", ascending=False).iloc[0]
    fastest = outfield.sort_values("top_speed_kmh", ascending=False).iloc[0]
    t, names = a.team, _names(a)
    text = (
        f"{_jersey(a, runner['player_id'])} covered the most ground, "
        f"{runner['distance_per90_m'] / 1000:.1f} km per 90 minutes. "
        f"{_jersey(a, sprinter['player_id'])} made the most sprints ({int(sprinter['sprints'])}) "
        f"and {_jersey(a, fastest['player_id'])} hit the top speed of "
        f"{fastest['top_speed_kmh']:.1f} km/h. "
        f"As teams, {names['home']} ran {t['home']['distance_km']:.1f} km "
        f"and {names['away']} {t['away']['distance_km']:.1f} km."
    )
    return {"title": "Physical workload", "text": text, "metric": "players"}


def fatigue(a: MatchAnalysis) -> dict:
    tl, names = a.timeline, _names(a)
    parts = []
    for team in TEAMS:
        mine = tl[tl["team"] == team].sort_values("bin")
        first = np.average(mine["hsr_per_min"].iloc[:3], weights=mine["minutes"].iloc[:3])
        last = np.average(mine["hsr_per_min"].iloc[-3:], weights=mine["minutes"].iloc[-3:])
        parts.append((team, first, last))
    text = (
        "High-speed running (>19.8 km/h), team total per minute, first 15 vs last 15 minutes: "
        + "; ".join(
            f"{names[t]} {f:.0f} → {lst:.0f} m/min"
            + (f" ({(lst / f - 1) * 100:+.0f}%)" if f > 0 else "")
            for t, f, lst in parts
        )
        + "."
    )
    return {"title": "Intensity over 90 minutes", "text": text, "metric": "timeline"}


def momentum(a: MatchAnalysis) -> dict:
    tl, names = a.timeline, _names(a)
    home = tl[tl["team"] == "home"].set_index("bin")
    best = home["possession"].idxmax()
    worst = home["possession"].idxmin()

    def label(b: int) -> str:
        start = int(home.loc[b, "start_minute"])
        end = "45+" if b == 8 else ("90+" if b == 17 else str(start + 5))
        return f"{start}–{end}'"

    away = tl[tl["team"] == "away"].set_index("bin")

    def shots(n: int) -> str:
        return "no shot" if n == 0 else ("1 shot" if n == 1 else f"{n} shots")

    sh_home, sh_away = int(home.loc[best, "shots"]), int(away.loc[worst, "shots"])
    text = (
        f"{names['home']}'s strongest spell was {label(best)}: "
        f"{_pct(home.loc[best, 'possession'])} of the ball and {shots(sh_home)}. "
        f"{names['away']}'s was {label(worst)}: "
        f"{_pct(away.loc[worst, 'possession'])} of the ball and {shots(sh_away)}."
    )
    if min(sh_home, sh_away) == 0:
        text += " Dominating the ball did not always turn into chances."
    return {"title": "Momentum swings", "text": text, "metric": "timeline"}


def passing_axis(a: MatchAnalysis) -> dict:
    parts, names = [], _names(a)
    for team in TEAMS:
        net = a.pass_networks[team]
        if not net["edges"]:
            continue
        top = max(net["edges"], key=lambda e: e["count"])
        parts.append(
            f"{names[team]}: {_jersey(a, top['a']).split(' ')[0]} ↔ "
            f"{_jersey(a, top['b']).split(' ')[0]} ({top['count']} passes, "
            f"{net['from_minute']:.0f}'–{net['until_minute']:.0f}')"
        )
    t = a.team
    text = (
        "Most-used passing links in each team's most-used lineup — "
        + "; ".join(parts)
        + f". Pass accuracy: {names['home']} {_pct(t['home']['pass_accuracy'])}, "
        f"{names['away']} {_pct(t['away']['pass_accuracy'])}."
    )
    return {"title": "Passing structure", "text": text, "metric": "network"}


def half_time_changes(clip: Clip, team: str) -> int:
    """Players of `team` on the pitch at the second-half kick-off who were not on it at the end of
    the first half."""
    p1, p2 = np.flatnonzero(clip.period == 1), np.flatnonzero(clip.period == 2)
    if not len(p1) or not len(p2):
        return 0
    cols = clip.team_columns(team)
    on_end = ~np.isnan(clip.xy[p1[-1], cols, 0])
    on_start = ~np.isnan(clip.xy[p2[0], cols, 0])
    return int(np.sum(on_start & ~on_end))


def half_time(a: MatchAnalysis) -> dict | None:
    """Only for matches where a team changed several players at the break."""
    clip, names = a.clip, _names(a)
    changes = {t: half_time_changes(clip, t) for t in TEAMS}
    team = max(TEAMS, key=lambda t: changes[t])
    if changes[team] < config.HALF_TIME_CHANGES_INSIGHT:
        return None
    opp = other(team)
    dt = 1.0 / clip.fps
    shot_period = clip.period[a.shots["start_frame"].to_numpy()]
    halves = {}
    for p in (1, 2):
        m = clip.period == p
        state = a.possession[m]
        minutes = m.sum() * dt / 60
        shots = a.shots[shot_period == p]
        halves[p] = {
            "poss": np.sum(state == CODES[team]) / max(np.sum(state != NONE), 1),
            "run": {
                t: np.nansum(a.speed[m][:, clip.team_columns(t)]) * dt / minutes for t in TEAMS
            },
            "shots": {t: int((shots["team"] == t).sum()) for t in TEAMS},
            "goals": {t: int(((shots["team"] == t) & shots["goal"]).sum()) for t in TEAMS},
        }
    h1, h2 = halves[1], halves[2]
    final = {t: a.team[t]["goals"] for t in TEAMS}
    run_change = h2["run"][team] / h1["run"][team] - 1
    text = (
        f"{names[team]} made {changes[team]} changes at half-time ({names[opp]}: {changes[opp]}). "
        f"Its share of the ball went from {_pct(h1['poss'])} to {_pct(h2['poss'])}, its shots from "
        f"{h1['shots'][team]}–{h1['shots'][opp]} in the first half to "
        f"{h2['shots'][team]}–{h2['shots'][opp]} in the second, and the score from "
        f"{h1['goals'][team]}–{h1['goals'][opp]} at the break to {final[team]}–{final[opp]}. "
        f"Team running per minute: {names[team]} {h1['run'][team]:,.0f} → "
        f"{h2['run'][team]:,.0f} m, {names[opp]} {h1['run'][opp]:,.0f} → {h2['run'][opp]:,.0f} m."
    )
    if abs(h2["poss"] - h1["poss"]) >= 0.1 and abs(run_change) < 0.05:
        text += (
            f" {names[team]}'s running rate barely changed ({run_change * 100:+.0f}%), so the "
            "swing shows in control of the ball, not in distance covered."
        )
    return {"title": "Half-time changes", "text": text, "metric": "timeline"}


def generate(a: MatchAnalysis) -> list[dict]:
    findings = (
        f(a)
        for f in (
            result_vs_control,
            half_time,
            shape_compression,
            pressing,
            momentum,
            fatigue,
            workload,
            passing_axis,
        )
    )
    return [f for f in findings if f is not None]
