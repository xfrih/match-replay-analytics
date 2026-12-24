"""Runs every metric on a `Clip` and collects the results in one `MatchAnalysis`."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import config, events, kinematics, overview, possession, shape
from .clip import TEAMS, Clip


@dataclass
class MatchAnalysis:
    clip: Clip
    speed: np.ndarray  # (n_frames, n_players) m/s, smoothed
    possession: np.ndarray  # (n_frames,) 0 / 1 home / 2 away
    events: pd.DataFrame  # events with attack-normalised coordinates
    players: pd.DataFrame  # player table: physical + event stats
    team: dict[str, dict[str, float]]  # team summary
    shape: pd.DataFrame  # team shape time series (5 Hz)
    shape_phase: pd.DataFrame  # mean shape per team and phase
    avg_positions: pd.DataFrame
    shots: pd.DataFrame
    timeline: pd.DataFrame  # one row per team and 5-minute bin
    pass_networks: dict[str, dict]
    spells: pd.DataFrame
    momentum: pd.DataFrame  # one row per minute: home / away attacking pressure
    key_events: list[dict]  # goals, cards, substitutions, half-time, full time


def timeline_bins(clip: Clip, bin_minutes: int = config.TIMELINE_BIN_MINUTES) -> np.ndarray:
    """Bin index per frame. Stoppage time joins the last bin of its half, so both halves have
    the same number of bins (bins 0-8 are the first half, 9-17 the second)."""
    per_half = 45 // bin_minutes
    minute = clip.match_minute()
    out = np.empty(clip.n_frames, dtype=int)
    for p in clip.periods:
        mask = clip.period == p
        in_half = minute[mask] - 45 * (p - 1)
        out[mask] = np.minimum((in_half // bin_minutes).astype(int), per_half - 1) + per_half * (
            p - 1
        )
    return out


def build_timeline(
    clip: Clip,
    spd: np.ndarray,
    poss: np.ndarray,
    shp: pd.DataFrame,
    ev: pd.DataFrame,
    bin_minutes: int = config.TIMELINE_BIN_MINUTES,
) -> pd.DataFrame:
    bins = timeline_bins(clip, bin_minutes)
    per_half = 45 // bin_minutes
    dt = 1.0 / clip.fps
    shape_bins = bins[shp["frame"].to_numpy()]
    ev_bins = bins[ev["start_frame"].to_numpy()]
    rows = []
    for b in range(per_half * len(clip.periods)):
        in_bin = bins == b
        if not in_bin.any():  # e.g. a short test clip
            continue
        bin_minutes_played = in_bin.sum() * dt / 60.0  # stoppage time makes the last bin longer
        home_f = int(np.sum(poss[in_bin] == possession.HOME))
        away_f = int(np.sum(poss[in_bin] == possession.AWAY))
        for team in TEAMS:
            cols = clip.team_columns(team)
            own = home_f if team == "home" else away_f
            team_shape = shp[(shape_bins == b) & (shp["team"] == team)]
            out_shape = team_shape[team_shape["phase"] == "out"]
            team_ev = ev[(ev_bins == b) & (ev["team"] == team)]
            rows.append(
                {
                    "bin": b,
                    "period": 1 + b // per_half,
                    "start_minute": (b % per_half) * bin_minutes + 45 * (b // per_half),
                    "team": team,
                    "possession": own / max(home_f + away_f, 1),
                    "minutes": bin_minutes_played,
                    # team totals per minute, so the stoppage-time bins stay comparable
                    "distance_per_min": float(
                        np.nansum(spd[in_bin][:, cols]) * dt / bin_minutes_played
                    ),
                    "hsr_per_min": float(
                        np.nansum(
                            np.where(
                                spd[in_bin][:, cols] >= config.HSR_SPEED, spd[in_bin][:, cols], 0
                            )
                        )
                        * dt
                        / bin_minutes_played
                    ),
                    "area_out": float(out_shape["area"].mean()) if len(out_shape) else np.nan,
                    "def_line_out": float(out_shape["def_line_m"].mean())
                    if len(out_shape)
                    else np.nan,
                    "width": float(team_shape["width"].mean()) if len(team_shape) else np.nan,
                    "passes": int((team_ev["type"] == "PASS").sum()),
                    "shots": int((team_ev["type"] == "SHOT").sum()),
                }
            )
    return pd.DataFrame(rows)


def match_speed(clip: Clip) -> np.ndarray:
    """Speed (m/s) per frame and player: the provider's channel when the source has one (only
    glitch-filtered), otherwise derived from positions (`kinematics.velocities`)."""
    if clip.speed is None:
        return kinematics.speed(kinematics.velocities(clip.xy, clip.period, clip.fps))
    spd = np.array(clip.speed, dtype=float)
    spd[spd > config.MAX_PLAUSIBLE_SPEED] = np.nan
    spd[np.isnan(clip.xy[..., 0])] = np.nan
    return spd


def match_possession(clip: Clip) -> np.ndarray:
    """Possession per frame: the provider's annotation if any, otherwise rebuilt from events."""
    if clip.possession is not None:
        return np.asarray(clip.possession, dtype=np.uint8)
    return possession.possession_per_frame(clip.events, clip.n_frames)


def analyse(clip: Clip) -> MatchAnalysis:
    spd = match_speed(clip)
    poss = match_possession(clip)
    ev = events.with_attack_coords(clip)

    physical = kinematics.player_physical_summary(clip, spd)
    ev_stats = events.player_event_stats(clip, ev)
    players = clip.players.merge(physical, on="player_id").merge(ev_stats, on="player_id")

    team = events.team_event_summary(clip, ev, poss)
    share = possession.possession_share(poss)
    spells = possession.possession_spells(poss, clip.period, clip.fps)
    ball = overview.filled_ball(clip)
    att = overview.attacks(clip, poss, spells, ev, ball)
    set_pieces = overview.set_piece_counts(ev)
    subs = overview.substitutions(clip)
    for t in TEAMS:
        team[t].update(att[t])
        team[t].update(set_pieces[t])
        team[t]["substitutions"] = sum(1 for s in subs if s["team"] == t and s["on"])
        mine = players[players["team"] == t]
        team[t]["possession"] = share[t]
        team[t]["distance_km"] = float(mine["distance_m"].sum() / 1000)
        team[t]["hsr_km"] = float(mine["hsr_m"].sum() / 1000)
        team[t]["sprints"] = int(mine["sprints"].sum())
        team_spells = spells[spells["team"] == t]["duration_s"]
        team[t]["spells"] = int(len(team_spells))
        team[t]["avg_spell_s"] = float(team_spells.mean()) if len(team_spells) else 0.0
        for metric in clip.missing_metrics:  # unavailable in this source, not zero
            if metric in team[t]:
                team[t][metric] = float("nan")

    shp = shape.team_shape_timeseries(clip, poss)
    return MatchAnalysis(
        clip=clip,
        speed=spd,
        possession=poss,
        events=ev,
        players=players,
        team=team,
        shape=shp,
        shape_phase=shape.shape_by_phase(shp),
        avg_positions=shape.average_positions(clip, poss),
        shots=events.shots_table(clip, ev),
        timeline=build_timeline(clip, spd, poss, shp, ev),
        pass_networks={t: events.pass_network(clip, ev, poss, t) for t in TEAMS},
        spells=spells,
        momentum=overview.momentum(clip, poss, ball),
        key_events=overview.key_events(clip, ev, subs),
    )
