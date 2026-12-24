"""Event-based metrics: passing, shots, pressing (PPDA) and pass networks."""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import config
from .clip import TEAMS, Clip, other
from .possession import CODES


def with_attack_coords(clip: Clip, events: pd.DataFrame | None = None) -> pd.DataFrame:
    """Add `*_xa` / `*_ya` columns: coordinates from the acting team's point of view
    (that team attacks towards +x)."""
    ev = (clip.events if events is None else events).copy()
    sign = np.array([clip.direction(t, p) for t, p in zip(ev["team"], ev["period"])])
    for col in ("start", "end"):
        ev[f"{col}_xa"] = ev[f"{col}_x"] * sign
        ev[f"{col}_ya"] = ev[f"{col}_y"] * sign
    return ev


def is_failed_pass(ev: pd.DataFrame) -> pd.Series:
    """BALL LOST events that were a pass attempt (not a dispossession, offside, ...)."""
    lost = ev["type"] == "BALL LOST"
    non_pass = ev["subtype"].apply(lambda s: any(tag in s for tag in config.NON_PASS_BALL_LOST))
    return lost & ~non_pass


def is_goal(subtype: str) -> bool:
    return subtype.endswith("GOAL") or "-GOAL" in subtype


def goal_mask(subtypes: pd.Series) -> pd.Series:
    """Boolean mask of goals; stays boolean on an empty series (map() would give object)."""
    return subtypes.map(is_goal).astype(bool)


def shots_table(clip: Clip, ev: pd.DataFrame) -> pd.DataFrame:
    shots = ev[ev["type"] == "SHOT"].copy()
    minute = clip.match_minute()
    shots["minute"] = minute[shots["start_frame"].to_numpy()]
    shots["goal"] = goal_mask(shots["subtype"])
    shots["on_target"] = shots["subtype"].str.contains("ON TARGET") | shots["goal"]
    shots["header"] = shots["subtype"].str.contains("HEAD")
    # distance and angle to the goal centre, from the shooter's attacking point of view
    shots["distance_m"] = np.hypot(config.HALF_LENGTH - shots["start_xa"], shots["start_ya"])
    cols = [
        "team",
        "from_player",
        "minute",
        "start_frame",
        "start_xa",
        "start_ya",
        "end_xa",
        "end_ya",
        "subtype",
        "goal",
        "on_target",
        "header",
        "distance_m",
    ]
    return shots[cols].reset_index(drop=True)


def ppda(ev: pd.DataFrame, team: str, possession: np.ndarray) -> float:
    """Passes allowed per defensive action: opponent pass attempts in their own 60 % of the
    pitch divided by `team`'s defensive actions in the same zone. Lower = more intense press.

    Defensive actions = duels fought while the opponent had the ball (an event log may record
    *both* sides of every duel, so the attacker's side is dropped), interceptions, thefts and
    tackles, blocks, and fouls committed (logged as FAULT RECEIVED by the opponent). Each source
    only has some of these (SoccerTrack: no duels or fouls), so PPDA is comparable within a
    source, not across sources.
    """
    opp = other(team)
    # Opponent's own 60 %: in the opponent's attacking frame, x below -52.5 + 0.6 * 105.
    limit = -config.HALF_LENGTH + config.PPDA_ZONE_FRACTION * config.PITCH_LENGTH
    opp_pass = ev[(ev["team"] == opp) & ((ev["type"] == "PASS") | is_failed_pass(ev))]
    passes = int((opp_pass["start_xa"] < limit).sum())
    # The same zone in the pressing team's attacking frame is x above -limit.
    in_zone = (ev["team"] == team) & (ev["start_xa"] > -limit)
    defending = possession[ev["start_frame"].to_numpy()] == CODES[opp]
    duels = in_zone & (ev["type"] == "CHALLENGE") & defending
    steals = (
        in_zone
        & (ev["type"] == "RECOVERY")
        & ev["subtype"].str.contains("INTERCEPTION|THEFT|TACKLE")
    )
    blocks = in_zone & (ev["type"] == "BLOCK")
    fouls = (ev["team"] == opp) & (ev["type"] == "FAULT RECEIVED") & (ev["start_xa"] < limit)
    n_actions = int(duels.sum() + steals.sum() + blocks.sum() + fouls.sum())
    return passes / n_actions if n_actions else float("nan")


def player_event_stats(clip: Clip, ev: pd.DataFrame) -> pd.DataFrame:
    passes = ev[ev["type"] == "PASS"]
    failed = ev[is_failed_pass(ev)]
    progressive = passes[(passes["end_xa"] - passes["start_xa"]) >= config.PROGRESSIVE_PASS_METRES]
    shots = ev[ev["type"] == "SHOT"]
    rec = ev[ev["type"] == "RECOVERY"]
    duels = ev[ev["type"] == "CHALLENGE"]
    won = duels[duels["subtype"].str.contains("WON")]
    out = pd.DataFrame({"player_id": clip.players["player_id"]})

    def count(df: pd.DataFrame, col: str = "from_player") -> pd.Series:
        return out["player_id"].map(df[col].value_counts()).fillna(0).astype(int)

    out["passes"] = count(passes)
    out["pass_attempts"] = out["passes"] + count(failed)
    out["pass_accuracy"] = np.where(
        out["pass_attempts"] > 0, out["passes"] / out["pass_attempts"].clip(lower=1), np.nan
    )
    out["passes_received"] = count(passes, "to_player")
    out["progressive_passes"] = count(progressive)
    out["shots"] = count(shots)
    out["goals"] = count(shots[goal_mask(shots["subtype"])])
    out["recoveries"] = count(rec)
    out["duels"] = count(duels)
    out["duels_won"] = count(won)
    return out


def team_event_summary(
    clip: Clip, ev: pd.DataFrame, possession: np.ndarray
) -> dict[str, dict[str, float]]:
    summary = {}
    for team in TEAMS:
        mine = ev[ev["team"] == team]
        passes = int((mine["type"] == "PASS").sum())
        attempts = passes + int(is_failed_pass(mine).sum())
        shots = mine[mine["type"] == "SHOT"]
        prog = mine[
            (mine["type"] == "PASS")
            & ((mine["end_xa"] - mine["start_xa"]) >= config.PROGRESSIVE_PASS_METRES)
        ]
        final_third = mine[
            (mine["type"] == "PASS")
            & (mine["end_xa"] > config.HALF_LENGTH / 3)
            & (mine["start_xa"] <= config.HALF_LENGTH / 3)
        ]
        summary[team] = {
            "passes": passes,
            "pass_attempts": attempts,
            "pass_accuracy": passes / attempts if attempts else float("nan"),
            "progressive_passes": int(len(prog)),
            "final_third_entries": int(len(final_third)),
            "shots": int(len(shots)),
            "shots_on_target": int(shots["subtype"].str.contains("ON TARGET").sum()),
            "goals": int(goal_mask(shots["subtype"]).sum()),
            "recoveries": int((mine["type"] == "RECOVERY").sum()),
            "ppda": ppda(ev, team, possession),
            "yellow_cards": int(
                ((mine["type"] == "CARD") & mine["subtype"].str.contains("YELLOW")).sum()
            ),
        }
    return summary


def lineup_window(clip: Clip, team: str) -> tuple[int, int, np.ndarray]:
    """Longest stretch of the match in which `team` fielded the same players.

    A lineup changes when a player appears for the first time (substitute on) or leaves for
    the last time (substituted off or sent off). Returns (start_frame, end_frame, columns of
    the players on the pitch). Using the longest window instead of "until the first
    substitution" avoids networks built on 30 minutes after an early injury.
    """
    cols = clip.team_columns(team)
    changes = {0, clip.n_frames}
    for c in cols:
        on = np.flatnonzero(~np.isnan(clip.xy[:, c, 0]))
        if len(on) == 0:
            continue
        if on[0] > 0:
            changes.add(int(on[0]))
        if on[-1] < clip.n_frames - 1:
            changes.add(int(on[-1]) + 1)
    bounds = sorted(changes)
    start, end = max(zip(bounds[:-1], bounds[1:]), key=lambda w: w[1] - w[0])
    mid = (start + end) // 2
    present = cols[~np.isnan(clip.xy[mid, cols, 0])]
    return start, end, present


def pass_network(
    clip: Clip,
    ev: pd.DataFrame,
    possession: np.ndarray,
    team: str,
    min_passes: int = config.PASS_NETWORK_MIN_PASSES,
) -> dict:
    """Pass network of the team's most-used lineup (see `lineup_window`).

    Node position = the player's mean attack-normalised tracking position while the player's
    team had the ball (more faithful than averaging pass locations).
    Node size = passes made + received.
    """
    start, end, players = lineup_window(clip, team)
    ids = clip.players.loc[players, "player_id"].tolist()

    frames = np.arange(start, end, config.SHAPE_SAMPLE_STEP)
    frames = frames[possession[frames] == CODES[team]]
    direction = clip.direction_per_frame(team)[frames]
    pos = clip.xy[frames][:, players] * direction[:, None, None]
    mean = np.nanmean(pos, axis=0)

    passes = ev[
        (ev["team"] == team)
        & (ev["type"] == "PASS")
        & (ev["start_frame"] >= start)
        & (ev["start_frame"] < end)
        & ev["from_player"].isin(ids)
        & ev["to_player"].isin(ids)
    ]
    pair = passes.apply(lambda r: tuple(sorted((r["from_player"], r["to_player"]))), axis=1)
    pair_counts = pair.value_counts() if len(passes) else pd.Series(dtype=int)
    involvement = (
        passes["from_player"].value_counts().add(passes["to_player"].value_counts(), fill_value=0)
    )

    jersey = dict(zip(clip.players["player_id"], clip.players["jersey"]))
    nodes = [
        {
            "id": pid,
            "jersey": int(jersey[pid]),
            "x": round(float(mean[k, 0]), 1),
            "y": round(float(mean[k, 1]), 1),
            "involvement": int(involvement.get(pid, 0)),
        }
        for k, pid in enumerate(ids)
    ]
    edges = [
        {"a": a, "b": b, "count": int(n)} for (a, b), n in pair_counts.items() if n >= min_passes
    ]
    minute = clip.match_minute()
    return {
        "nodes": nodes,
        "edges": edges,
        "passes": int(len(passes)),
        "from_minute": round(float(minute[start]), 1),
        "until_minute": round(float(minute[min(end, clip.n_frames - 1)]), 1),
    }
