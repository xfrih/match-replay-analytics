"""Match-overview metrics in the style of a live-score app: attack momentum per minute, attacks
and dangerous attacks, corners, cards, substitutions and the key-event timeline.

Definitions (thresholds in `config.py`):
- Zone of the ball, from the team in possession's point of view: the attacking third is the last
  third of the pitch, the box is the opponent's penalty area. Short gaps in the ball tracking are
  filled with the last position for up to `BALL_FILL_SECONDS`.
- Attack momentum: per minute, seconds of possession with the ball in the attacking third, a
  second in the box counting `MOMENTUM_BOX_WEIGHT` times. The chart shows home minus away.
- Attack: a possession spell in which the ball reaches the attacking third. Dangerous attack: a
  spell in which it reaches the box or that ends in a shot.
- Substitution: a player who first appears after the start of a half came on, one whose last
  appearance ends before the end of the match went off. An "on" and an "off" of the same team
  within `SUB_PAIR_SECONDS` form one substitution.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import config
from .clip import TEAMS, Clip
from .events import goal_mask
from .possession import CODES

OUT, THIRD, BOX = 0, 1, 2


def filled_ball(clip: Clip) -> np.ndarray:
    """Ball positions with gaps of up to BALL_FILL_SECONDS filled forward, per half."""
    out = np.full_like(clip.ball, np.nan)
    limit = int(config.BALL_FILL_SECONDS * clip.fps)
    for p in clip.periods:
        m = clip.period == p
        out[m] = pd.DataFrame(clip.ball[m]).ffill(limit=limit).to_numpy(copy=True)
    return out


def ball_zone(clip: Clip, team: str, ball: np.ndarray) -> np.ndarray:
    """(n_frames,) OUT / THIRD / BOX of the ball from `team`'s attacking point of view."""
    d = clip.direction_per_frame(team)
    xa, ya = ball[:, 0] * d, ball[:, 1] * d
    zone = np.zeros(clip.n_frames, dtype=np.int8)
    zone[xa > config.HALF_LENGTH - config.PITCH_LENGTH / 3] = THIRD
    box = (xa > config.HALF_LENGTH - config.PENALTY_BOX_DEPTH) & (
        np.abs(ya) < config.PENALTY_BOX_HALF_WIDTH
    )
    zone[box] = BOX
    return zone


def momentum(clip: Clip, possession: np.ndarray, ball: np.ndarray | None = None) -> pd.DataFrame:
    """One row per minute of each half: period, minute on the match clock, home / away pressure
    (weighted seconds) and net = home - away."""
    ball = filled_ball(clip) if ball is None else ball
    dt = 1.0 / clip.fps
    weight = {}
    for team in TEAMS:
        zone = ball_zone(clip, team, ball)
        w = np.where(zone == BOX, config.MOMENTUM_BOX_WEIGHT, np.where(zone == THIRD, 1.0, 0.0))
        weight[team] = np.where(possession == CODES[team], w, 0.0) * dt
    rows = []
    for p in clip.periods:
        idx = np.flatnonzero(clip.period == p)
        minute_in_half = (np.arange(len(idx)) * dt // 60).astype(int)
        for m in np.unique(minute_in_half):
            sel = idx[minute_in_half == m]
            h, a = float(weight["home"][sel].sum()), float(weight["away"][sel].sum())
            rows.append(
                {
                    "period": p,
                    "minute": int(45 * (p - 1) + m),
                    "seconds": round(len(sel) * dt, 1),
                    "home": round(h, 2),
                    "away": round(a, 2),
                    "net": round(h - a, 2),
                }
            )
    return pd.DataFrame(rows)


def attacks(
    clip: Clip,
    possession: np.ndarray,
    spells: pd.DataFrame,
    events: pd.DataFrame,
    ball: np.ndarray | None = None,
) -> dict[str, dict[str, int]]:
    """Attacks and dangerous attacks per team (see the module docstring)."""
    ball = filled_ball(clip) if ball is None else ball
    shots = events[events["type"] == "SHOT"]
    out = {}
    for team in TEAMS:
        zone = ball_zone(clip, team, ball)
        team_shots = shots[shots["team"] == team]["start_frame"].to_numpy()
        n_att = n_dang = 0
        for r in spells[spells["team"] == team].itertuples(index=False):
            s = int(r.start_frame)
            e = s + int(round(r.duration_s * clip.fps))
            top = int(zone[s:e].max()) if e > s else OUT
            shot = bool(((team_shots >= s) & (team_shots <= e)).any())
            n_att += top >= THIRD or shot
            n_dang += top == BOX or shot
        out[team] = {"attacks": int(n_att), "dangerous_attacks": int(n_dang)}
    return out


def set_piece_counts(events: pd.DataFrame) -> dict[str, dict[str, int]]:
    """Corners and cards per team from the event log."""
    out = {}
    for team in TEAMS:
        mine = events[events["team"] == team]
        sub = mine["subtype"].fillna("")
        cards = mine["type"] == "CARD"
        out[team] = {
            "corners": int(((mine["type"] == "SET PIECE") & sub.str.contains("CORNER")).sum()),
            "yellow_cards": int((cards & sub.str.contains("YELLOW")).sum()),
            "red_cards": int((cards & sub.str.contains("RED")).sum()),
        }
    return out


def appearances(clip: Clip) -> list[tuple[int, int, int]]:
    """(player column, first frame, last frame) of every stint on the pitch. Gaps shorter than
    TRACKING_GAP_SECONDS (tracking dropouts) do not split a stint."""
    gap = int(config.TRACKING_GAP_SECONDS * clip.fps)
    out = []
    for c in range(clip.xy.shape[1]):
        on = np.flatnonzero(~np.isnan(clip.xy[:, c, 0]))
        if not len(on):
            continue
        breaks = np.flatnonzero(np.diff(on) > gap)
        starts = np.r_[on[0], on[breaks + 1]]
        ends = np.r_[on[breaks], on[-1]]
        out += [(c, int(s), int(e)) for s, e in zip(starts, ends)]
    return out


def substitutions(clip: Clip) -> list[dict]:
    """Substitutions in match order: frame, team, player on, player off (ids; None when the
    other side of the change is not seen, e.g. a player sent off)."""
    first = {p: clip.period_start_frame(p) for p in clip.periods}
    last = {p: int(np.flatnonzero(clip.period == p)[-1]) for p in clip.periods}
    stints = appearances(clip)
    starts = {(c, s) for c, s, _ in stints}
    ends = {(c, e) for c, _, e in stints}

    def continues_from_previous_half(c: int, s: int) -> bool:
        prev = [p for p in clip.periods if first[p] == s and p - 1 in last]
        return bool(prev) and (c, last[prev[0] - 1]) in ends

    def continues_in_next_half(c: int, e: int) -> bool:
        nxt = [p for p in clip.periods if last[p] == e and p + 1 in first]
        return bool(nxt) and (c, first[nxt[0] + 1]) in starts

    teams = clip.players["team"].to_numpy()
    ids = clip.players["player_id"].to_numpy()
    ons, offs = [], []
    for c, s, e in stints:
        if s != 0 and not continues_from_previous_half(c, s):
            ons.append((s, teams[c], ids[c]))
        if e != clip.n_frames - 1 and not continues_in_next_half(c, e):
            offs.append((min(e + 1, clip.n_frames - 1), teams[c], ids[c]))
    ons.sort()
    offs.sort()
    window = int(config.SUB_PAIR_SECONDS * clip.fps)
    used: set[int] = set()
    out = []
    for f, team, pid in ons:
        near = [
            k
            for k, (g, t, _) in enumerate(offs)
            if k not in used and t == team and abs(g - f) <= window
        ]
        k = min(near, key=lambda k: abs(offs[k][0] - f), default=None)
        if k is not None:
            used.add(k)
        out.append(
            {"frame": int(f), "team": team, "on": pid, "off": None if k is None else offs[k][2]}
        )
    for k, (g, team, pid) in enumerate(offs):
        if k not in used:
            out.append({"frame": int(g), "team": team, "on": None, "off": pid})
    return sorted(out, key=lambda r: (r["frame"], r["team"]))


def _row(kind: str, frame, team: str, player, detail: str) -> dict:
    player = None if player is None or pd.isna(player) else int(player)
    return {"kind": kind, "frame": int(frame), "team": team, "player": player, "detail": detail}


def key_events(clip: Clip, events: pd.DataFrame, subs: list[dict]) -> list[dict]:
    """Timeline rows: goals (with the running score), cards, substitutions, half-time and full
    time. Frames are tracking frames; minutes are on the match clock."""
    minute = clip.match_minute()
    jersey = dict(zip(clip.players["player_id"], clip.players["jersey"]))
    rows = []
    shots = events[events["type"] == "SHOT"]
    for r in shots[goal_mask(shots["subtype"])].itertuples(index=False):
        rows.append(_row("goal", r.start_frame, r.team, jersey.get(r.from_player), r.subtype))
    cards = events[events["type"] == "CARD"]
    for r in cards.itertuples(index=False):
        kind = "red_card" if "RED" in r.subtype else "yellow_card"
        rows.append(_row(kind, r.start_frame, r.team, jersey.get(r.from_player), r.subtype))
    for s in subs:
        row = _row("substitution", s["frame"], s["team"], jersey.get(s["on"]), "")
        row["player_off"] = jersey.get(s["off"])
        rows.append(row)
    rows.sort(key=lambda r: (r["frame"], r["kind"] != "goal"))
    score = {"home": 0, "away": 0}
    out = []
    periods = clip.periods
    for p in periods:
        start, end = clip.period_start_frame(p), int(np.flatnonzero(clip.period == p)[-1])
        out.append({"kind": "kick_off", "frame": start, "period": p})
        for r in rows:
            if not start <= r["frame"] <= end:
                continue
            if r["kind"] == "goal":
                score[r["team"]] += 1
                r["score"] = dict(score)
            r["period"] = p
            out.append(r)
        kind = "half_time" if p < periods[-1] else "full_time"
        out.append({"kind": kind, "frame": end, "period": p, "score": dict(score)})
    for r in out:
        f = r["frame"]
        p = int(clip.period[f])
        in_half = minute[f] - 45 * (p - 1)
        r["minute"] = round(float(minute[f]), 2)
        # "45+2'" for stoppage time
        r["clock"] = (
            f"{45 * p}+{int(in_half - 45) + 1}'" if in_half >= 45 else f"{int(minute[f]) + 1}'"
        )
    return out
