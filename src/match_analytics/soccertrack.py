"""Importer for SoccerTrack v2: full matches of University of Tsukuba teams (CC BY 4.0).

Dataset: https://huggingface.co/datasets/atomscott/soccertrack-v2 (gated: log in and accept the
terms to download). Paper: Scott et al., "SoccerTrack v2", arXiv:2508.01802. Three files per match
`<id>`, all placed in one folder (default `data/soccertrack/<id>/`):

- `raw/<id>/<id>_tracker_box_metadata.xml`: periods, pitch size, teams, players (shirt number,
  position).
- `raw/<id>/<id>_tracker_box_data.xml`: 25 Hz tracking of every player and the ball. Positions are
  normalised to [0, 1] with the origin at the corner on the far touchline as seen from the camera.
  Each frame also carries a provider speed per player and a ball status (HOME / AWAY / NEUTRAL /
  BALLOUT).
- `bas/<id>/<id>_12_class_events.json`: ball-action spotting labels in 12 classes. `frame` counts
  from the first frame of each half of the released video.

Quirks handled here:
- Positions are rounded to 0.01, which is 1.05 m along the pitch and 0.68 m across. Differentiating
  them frame by frame turns every rounding step into a 26 m/s jump, so this importer keeps the
  provider's speed channel and smooths positions only for the replay and the shape metrics.
- The released video, and therefore the event clock, can start a few frames after the tracking. The
  offset is estimated per half by lining the labelled player up with the ball
  (`estimate_event_offset`).
- The labels say `left` / `right` instead of a team, and the sides swap at half-time.
- The labels have no location, receiver or outcome. `convert_events` derives them; its docstring
  lists the rules.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from . import config
from .clip import TEAMS, Clip
from .possession import AWAY, HOME, NONE

PERIODS = {"FIRST_HALF": 1, "SECOND_HALF": 2}
BALL_STATUS = {"HOME": HOME, "AWAY": AWAY, "NEUTRAL": NONE, "BALLOUT": NONE}


def to_metres(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Normalised [0, 1] coordinates (origin at the far-touchline corner) -> metres (origin at
    the centre spot, +y towards the far touchline)."""
    return (x - 0.5) * config.PITCH_LENGTH, -(y - 0.5) * config.PITCH_WIDTH


POSITION_SMOOTHING = 13  # frames; undoes the 1 m rounding staircase for players
BALL_SMOOTHING = 5  # frames; the ball changes direction too fast for a longer window
MAX_EVENT_OFFSET = 50  # frames searched either way when aligning labels with the tracking
MAX_PASS_SECONDS = 5.0  # a pass arrow never lasts longer than this
MAX_SHOT_SECONDS = 2.0

# Ball-action label -> pass kind (subtype) for the labels that are pass attempts.
PASS_KINDS = {
    "PASS": "",
    "HIGH PASS": "HIGH",
    "CROSS": "CROSS",
    "THROW IN": "THROW IN",
    "FREE KICK": "FREE KICK",
}
SET_PIECES = ("THROW IN", "FREE KICK")
DEFENSIVE_LABELS = ("BALL PLAYER BLOCK", "PLAYER SUCCESSFUL TACKLE")
KNOWN_LABELS = {*PASS_KINDS, *DEFENSIVE_LABELS, "DRIVE", "SHOT", "GOAL", "HEADER", "OUT"}

SOURCE = {
    "name": "SoccerTrack v2",
    "url": "https://huggingface.co/datasets/atomscott/soccertrack-v2",
    "license": "CC BY 4.0",
    "license_url": "https://creativecommons.org/licenses/by/4.0/",
    "citation": "Scott, A., Uchida, I., Kuroda, K., Kim, Y. and Fujii, K. (2025). SoccerTrack v2: "
    "A Full-Pitch Panoramic Video Dataset for Game State Reconstruction and Ball Action Spotting. "
    "arXiv:2508.01802.",
    "method": {
        "data": "SoccerTrack v2 (Nagoya University and University of Tsukuba, CC BY 4.0): a full "
        "match between the University of Tsukuba first team and its B team, filmed by a fixed 4K "
        "panoramic camera. 25 Hz tracking of every player and the ball, plus ball-action labels in "
        "12 classes. Team names, shirt numbers and positions come from the dataset; player names "
        "are not published.",
        "speed": "The provider's speed channel. Raw positions are rounded to about 1 m, so "
        "frame-to-frame differences are unusable (every rounding step is a 26 m/s jump). Positions "
        "are smoothed over 0.5 s for the replay and team shape only. Top speed is the fastest "
        "speed held for at least 0.5 s.",
        "possession": "Annotated by the provider frame by frame (ball status home / away). "
        "Contested and dead-ball frames count for nobody.",
        "possession_short": "provider annotation",
        "ppda": "Opponent pass attempts in their own 60% of the pitch, divided by the pressing "
        "team's tackles, blocks and interceptions there. The labels have no duels or fouls, and "
        "interceptions are inferred, so compare it between the teams and halves of this match, not "
        "with PPDA from other data providers.",
        "passes": "The labels have no outcome or receiver. A pass, cross, throw-in or free kick is "
        "complete when the next labelled action is by a team-mate, who becomes the receiver. "
        "Event locations are the tracked ball at the labelled frame.",
        "corners": "Not labelled. A corner is inferred when a pass or cross directly follows an "
        "out-of-play label and starts within 4 m of a corner flag in the passing team's attacking "
        "half. On Metrica Sports' open sample games, where corners are labelled, the same rule "
        "found 12 of 18 corners with no false positives, so this count is a lower bound.",
        "limitations": "One match between two squads of the same university, so the results "
        "describe this match only. Many players played a single half, so per-90 rates mix full "
        "and partial appearances. Pass outcomes, receivers and interceptions are inferred from the "
        "order of the labels, and shots on target, duels and cards are not labelled. Distances and "
        "speeds come from the provider's tracking system, so compare them within this match, not "
        "with figures from other providers.",
    },
}
# Metrics this source cannot provide; the dashboard shows them as unavailable.
MISSING_METRICS = ("shots_on_target", "shot_body_part", "duels", "yellow_cards", "red_cards")


def files(match_id: str | int, folder: Path) -> dict[str, Path]:
    m = str(match_id)
    return {
        "metadata": folder / f"{m}_tracker_box_metadata.xml",
        "tracking": folder / f"{m}_tracker_box_data.xml",
        "events": folder / f"{m}_12_class_events.json",
    }


def available(match_id: str | int, folder: Path) -> bool:
    return all(p.exists() for p in files(match_id, folder).values())


def find_matches(root: Path) -> list[str]:
    """Match ids under `root` (one folder per match) that have all three files."""
    if not root.exists():
        return []
    return sorted(d.name for d in root.iterdir() if d.is_dir() and available(d.name, d))


# --------------------------------------------------------------------------- metadata
@dataclass
class Metadata:
    match_id: str
    kickoff_local: str
    pitch_length: float
    pitch_width: float
    team_name: dict[str, str]  # "home" / "away" -> English team name
    players: pd.DataFrame  # player_id, jersey, position, team


def read_metadata(path: Path) -> Metadata:
    root = ET.parse(path).getroot()
    match = root.find("match")
    pitch = root.find("pitch")
    side, name = {}, {}
    for team in root.find("teams").iter("team"):
        side[team.get("id")] = team.get("side")
        name[team.get("side")] = team.get("nameEn") or team.get("name")
    rows = [
        {
            "player_id": p.get("id"),
            "jersey": int(p.get("shirtNumber")),
            "position": p.get("position") or "",
            "team": side[p.get("teamId")],
        }
        for p in root.find("players").iter("player")
    ]
    return Metadata(
        match_id=match.get("matchId"),
        kickoff_local=match.get("matchDatetimeLocal", ""),
        pitch_length=float(pitch.get("width")),
        pitch_width=float(pitch.get("height")),
        team_name=name,
        players=pd.DataFrame(rows),
    )


# --------------------------------------------------------------------------- tracking
@dataclass
class RawTracking:
    period: np.ndarray  # (n,) int
    match_time_ms: np.ndarray  # (n,) float
    status: np.ndarray  # (n,) uint8 possession code from the ball status
    player_ids: list[str]  # order of the player axis
    xy: np.ndarray  # (n, p, 2) normalised [0, 1], NaN when absent
    speed: np.ndarray  # (n, p) provider speed, m/s, NaN when absent
    ball: np.ndarray  # (n, 2) normalised


def _num(text: str | None) -> float:
    try:
        return float(text)
    except (TypeError, ValueError):  # "NA", missing
        return float("nan")


def _loc(text: str) -> tuple[float, float]:
    x, y = text.strip("[] ").split(",")
    return _num(x), _num(y)


def read_tracking(path: Path) -> RawTracking:
    """Stream the tracking XML (about 200 MB per match, ~10 s) into arrays."""
    periods, times, status = [], [], []
    index: dict[str, int] = {}
    rf, rp, rx, ry, rs = [], [], [], [], []
    ball = []
    k = -1
    for _, elem in ET.iterparse(path, events=("end",)):
        if elem.tag != "frame":
            continue
        period = PERIODS.get(elem.get("eventPeriod"))
        if period is None:  # extra-time placeholders
            elem.clear()
            continue
        k += 1
        periods.append(period)
        times.append(float(elem.get("matchTime")))
        status.append(BALL_STATUS.get(elem.get("ballStatus"), NONE))
        bxy = (float("nan"), float("nan"))
        for child in elem:
            xy = _loc(child.get("loc", "[nan, nan]"))
            if child.tag == "ball":
                bxy = xy
                continue
            rf.append(k)
            rp.append(index.setdefault(child.get("playerId"), len(index)))
            rx.append(xy[0])
            ry.append(xy[1])
            rs.append(_num(child.get("speed")))
        ball.append(bxy)
        elem.clear()

    n, p = k + 1, len(index)
    xy = np.full((n, p, 2), np.nan)
    spd = np.full((n, p), np.nan)
    f, c = np.asarray(rf, dtype=int), np.asarray(rp, dtype=int)
    xy[f, c, 0], xy[f, c, 1] = rx, ry
    spd[f, c] = rs
    order = np.lexsort((np.asarray(times), np.asarray(periods)))
    return RawTracking(
        period=np.asarray(periods, dtype=int)[order],
        match_time_ms=np.asarray(times)[order],
        status=np.asarray(status, dtype=np.uint8)[order],
        player_ids=list(index),
        xy=xy[order],
        speed=spd[order],
        ball=np.asarray(ball, dtype=float).reshape(n, 2)[order],
    )


def smooth(xy: np.ndarray, period: np.ndarray, window: int) -> np.ndarray:
    """Centred rolling mean over `window` frames, per half, keeping NaN where the input is NaN.

    Works on (n, 2) or (n, p, 2) arrays."""
    flat = xy.reshape(len(xy), -1)
    out = np.full_like(flat, np.nan)
    for per in np.unique(period):
        m = period == per
        rolled = pd.DataFrame(flat[m]).rolling(window, center=True, min_periods=1).mean()
        out[m] = rolled.to_numpy(copy=True)
    out[np.isnan(flat)] = np.nan
    return out.reshape(xy.shape)


# --------------------------------------------------------------------------- events
def read_events(path: Path) -> pd.DataFrame:
    with path.open(encoding="utf-8") as fh:
        raw = json.load(fh)
    ev = pd.DataFrame(raw["actions"])
    if "player_id" not in ev:
        ev["player_id"] = None
    ev["period"] = ev["gameTime"].str.split(" - ").str[0].astype(int)
    ev["frame"] = ev["frame"].astype(int)
    ev["label"] = ev["label"].str.upper()
    ev["player_id"] = ev["player_id"].fillna("").astype(str)
    unknown = set(ev["label"]) - KNOWN_LABELS
    if unknown:
        raise ValueError(f"unknown ball-action labels: {sorted(unknown)}")
    ev = ev.sort_values(["period", "frame"], kind="stable").reset_index(drop=True)
    return ev[["period", "frame", "label", "team", "player_id"]]


def side_teams(ev: pd.DataFrame, team_of: dict[str, str]) -> dict[tuple[int, str], str]:
    """Map (period, "left" / "right") to "home" / "away" by majority vote of the labelled
    players."""
    votes = ev.assign(real=ev["player_id"].map(team_of)).dropna(subset=["real"])
    out = {}
    for (period, side), group in votes.groupby(["period", "team"]):
        out[(int(period), side)] = group["real"].value_counts().idxmax()
    for period in ev["period"].unique():  # a side with no identified player: the other team
        for side, opp in (("left", "right"), ("right", "left")):
            if (period, side) not in out and (period, opp) in out:
                out[(period, side)] = "away" if out[(period, opp)] == "home" else "home"
    return out


def estimate_event_offset(
    frames: np.ndarray, cols: np.ndarray, xy: np.ndarray, ball: np.ndarray, start: int, stop: int
) -> int:
    """Frame offset (label frame -> tracking index - `start`) that puts the labelled player closest
    to the ball, searched within +-MAX_EVENT_OFFSET. `xy` / `ball` in metres."""
    best, best_d = 0, np.inf
    for off in range(-MAX_EVENT_OFFSET, MAX_EVENT_OFFSET + 1):
        f = start + frames + off
        ok = (f >= start) & (f < stop)
        if ok.sum() < max(3, len(frames) // 2):  # most labels must land inside the half
            continue
        d = np.hypot(*(xy[f[ok], cols[ok]] - ball[f[ok]]).T)
        mean = np.nanmean(d)
        if mean < best_d:
            best, best_d = off, mean
    return best


def convert_events(
    labels: pd.DataFrame,
    team_of: dict[str, str],
    period: np.ndarray,
    time_s: np.ndarray,
    ball: np.ndarray,
    offsets: dict[int, int],
    home_direction: dict[int, int] | None = None,
) -> pd.DataFrame:
    """Turn ball-action labels into the event schema of `Clip` (see `clip.py`).

    Rules:
    - Team: the `left` / `right` side mapped per half (`side_teams`). If the labelled player
      belongs to the other team, the player is dropped and the side is kept (a few OUT labels).
    - Frame: label frame + the half's start index + the estimated offset
      (`estimate_event_offset`).
    - Location: the tracked ball at that frame.
    - PASS, HIGH PASS, CROSS, THROW IN and FREE KICK are pass attempts (throw-ins and free kicks
      also emit a SET PIECE row). The pass is complete (PASS) when the next label
      in the half is by a team-mate and is not OUT, and that team-mate is the receiver. Otherwise
      it is a BALL LOST with subtype OUT, BLOCKED or INTERCEPTION. In the INTERCEPTION case the
      opponent's action also emits a RECOVERY / INTERCEPTION row (inferred, not labelled).
    - Corners are not labelled. A pass attempt that directly follows an OUT label and starts within
      CORNER_TOLERANCE_METRES of a corner flag in the team's attacking half also emits a SET PIECE /
      CORNER KICK row (needs `home_direction`).
    - SHOT is a shot. GOAL is the shot that scored (the dataset labels the scoring action itself).
    - DRIVE becomes CARRY, HEADER stays HEADER, OUT becomes BALL OUT,
      PLAYER SUCCESSFUL TACKLE becomes RECOVERY / TACKLE and BALL PLAYER BLOCK becomes BLOCK.
    """
    starts = {p: int(np.flatnonzero(period == p)[0]) for p in np.unique(period)}
    stops = {p: int(np.flatnonzero(period == p)[-1]) for p in np.unique(period)}
    sides = side_teams(labels, team_of)

    def _at_corner(row, xy) -> bool:
        if home_direction is None or np.isnan(xy).any():
            return False
        d = home_direction[int(row.period)] * (1 if row.team == "home" else -1)
        tol = config.CORNER_TOLERANCE_METRES
        return bool(xy[0] * d > config.HALF_LENGTH - tol and abs(xy[1]) > config.HALF_WIDTH - tol)

    lab = labels.copy()
    lab["team"] = [sides.get((p, s), "") for p, s in zip(lab["period"], lab["team"])]
    lab = lab[lab["team"].isin(TEAMS)].reset_index(drop=True)
    wrong = lab["player_id"].map(team_of).fillna(lab["team"]) != lab["team"]
    lab.loc[wrong, "player_id"] = ""
    lab["f"] = [
        int(np.clip(starts[p] + f + offsets.get(p, 0), starts[p], stops[p]))
        for p, f in zip(lab["period"], lab["frame"])
    ]
    fps = config.FPS
    rows: list[dict] = []

    def emit(kind, sub, row, start, end, to_player=""):
        rows.append(
            {
                "team": row.team,
                "type": kind,
                "subtype": sub,
                "period": int(row.period),
                "start_frame": int(start),
                "end_frame": int(max(end, start)),
                "from_player": row.player_id,
                "to_player": to_player,
            }
        )

    for _, half in lab.groupby("period", sort=True):
        items = list(half.itertuples(index=False))
        for i, row in enumerate(items):
            nxt = items[i + 1] if i + 1 < len(items) else None
            f = row.f
            label = row.label
            if label in PASS_KINDS:
                kind = PASS_KINDS[label]
                if label in SET_PIECES:
                    emit("SET PIECE", label, row, f, f)
                elif i > 0 and items[i - 1].label == "OUT" and _at_corner(row, ball[f]):
                    emit("SET PIECE", "CORNER KICK", row, f, f)
                end = f if nxt is None else min(nxt.f, f + int(MAX_PASS_SECONDS * fps))
                if nxt is None or (nxt.team == row.team and nxt.label != "OUT"):
                    receiver = nxt.player_id if nxt is not None else ""
                    receiver = "" if receiver == row.player_id else receiver
                    emit("PASS", kind, row, f, end, receiver)
                    continue
                if nxt.label == "OUT":
                    outcome = "OUT"
                elif nxt.label == "BALL PLAYER BLOCK":
                    outcome = "BLOCKED"
                else:
                    outcome = "INTERCEPTION"
                emit("BALL LOST", "-".join(s for s in (kind, outcome) if s), row, f, end)
                if outcome == "INTERCEPTION" and nxt.label != "PLAYER SUCCESSFUL TACKLE":
                    emit("RECOVERY", "INTERCEPTION", nxt, nxt.f, nxt.f)
            elif label in ("SHOT", "GOAL"):
                end = f + int(MAX_SHOT_SECONDS * fps)
                if nxt is not None:
                    end = min(nxt.f, end)
                emit("SHOT", "GOAL" if label == "GOAL" else "", row, f, min(end, stops[row.period]))
            elif label == "DRIVE":
                same = nxt is not None and nxt.player_id == row.player_id and row.player_id
                emit("CARRY", "", row, f, nxt.f if same else f)
            elif label == "OUT":
                emit("BALL OUT", "", row, f, f)
            elif label == "PLAYER SUCCESSFUL TACKLE":
                emit("RECOVERY", "TACKLE", row, f, f)
            elif label == "BALL PLAYER BLOCK":
                emit("BLOCK", "", row, f, f)
            elif label == "HEADER":
                emit("HEADER", "", row, f, f)

    ev = pd.DataFrame(rows)
    s, e = ev["start_frame"].to_numpy(), ev["end_frame"].to_numpy()
    ev["start_time"], ev["end_time"] = time_s[s], time_s[e]
    ev["start_x"], ev["start_y"] = ball[s, 0], ball[s, 1]
    ev["end_x"], ev["end_y"] = ball[e, 0], ball[e, 1]
    return ev.sort_values(["start_frame", "end_frame"], kind="stable").reset_index(drop=True)


# --------------------------------------------------------------------------- loader
def load_match(match_id: str | int, folder: Path) -> Clip:
    """Load SoccerTrack v2 match `match_id` from `folder` into a `Clip`."""
    paths = files(match_id, folder)
    meta = read_metadata(paths["metadata"])
    if (meta.pitch_length, meta.pitch_width) != (config.PITCH_LENGTH, config.PITCH_WIDTH):
        raise ValueError(f"pitch {meta.pitch_length} x {meta.pitch_width} m is not supported")
    raw = read_tracking(paths["tracking"])

    # Players: home first, then by first appearance and shirt number.
    info = meta.players.set_index("player_id")
    unknown = [p for p in raw.player_ids if p not in info.index]
    if unknown:
        raise ValueError(f"tracked players missing from the metadata: {unknown}")
    present = ~np.isnan(raw.xy[..., 0])
    first_seen = present.argmax(axis=0)
    order = sorted(
        range(len(raw.player_ids)),
        key=lambda i: (
            TEAMS.index(info.at[raw.player_ids[i], "team"]),
            first_seen[i],
            info.at[raw.player_ids[i], "jersey"],
        ),
    )
    ids = [raw.player_ids[i] for i in order]
    players = pd.DataFrame(
        {
            "player_id": ids,
            "team": [info.at[p, "team"] for p in ids],
            "jersey": [int(info.at[p, "jersey"]) for p in ids],
            "position": [info.at[p, "position"] for p in ids],
        }
    )
    players["is_gk"] = players["position"] == "GK"
    players["is_starter"] = present[0, order]

    xn, yn = raw.xy[:, order, 0], raw.xy[:, order, 1]
    xy_raw = np.stack(to_metres(xn, yn), axis=-1)
    ball_raw = np.stack(to_metres(raw.ball[:, 0], raw.ball[:, 1]), axis=-1)
    speed = raw.speed[:, order]
    speed[np.isnan(xy_raw[..., 0])] = np.nan
    period = raw.period
    time_s = raw.match_time_ms / 1000.0

    home_dir: dict[int, int] = {}
    gk_home = np.flatnonzero(players["is_gk"].to_numpy() & (players["team"] == "home").to_numpy())
    for p in np.unique(period):
        gk_x = np.nanmean(xy_raw[period == p][:, gk_home, 0])
        home_dir[int(p)] = 1 if gk_x < 0 else -1

    labels = read_events(paths["events"])
    team_of = dict(zip(players["player_id"], players["team"]))
    col = {pid: i for i, pid in enumerate(ids)}
    offsets = {}
    for p in np.unique(period):
        lp = labels[(labels["period"] == p) & labels["player_id"].isin(col)]
        idx = np.flatnonzero(period == p)
        offsets[int(p)] = estimate_event_offset(
            lp["frame"].to_numpy(),
            lp["player_id"].map(col).to_numpy(),
            xy_raw,
            ball_raw,
            int(idx[0]),
            int(idx[-1]) + 1,
        )
    events = convert_events(labels, team_of, period, time_s, ball_raw, offsets, home_dir)

    return Clip(
        game_id=f"soccertrack-{match_id}",
        fps=config.FPS,
        period=period,
        time_s=time_s,
        players=players,
        xy=smooth(xy_raw, period, POSITION_SMOOTHING),
        ball=smooth(ball_raw, period, BALL_SMOOTHING),
        events=events,
        home_direction=home_dir,
        team_names={"home": _short(meta.team_name["home"]), "away": _short(meta.team_name["away"])},
        team_full_names={k: v.replace(" - ", " ") for k, v in meta.team_name.items()},
        possession=raw.status,
        speed=speed,
        source={**SOURCE, "kickoff_local": meta.kickoff_local, "event_offsets": offsets},
        missing_metrics=MISSING_METRICS,
    )


def _short(name: str) -> str:
    """'University of Tsukuba - B' -> 'Tsukuba B'."""
    short = name.replace("University of ", "").replace(" - ", " ")
    return short.strip()
