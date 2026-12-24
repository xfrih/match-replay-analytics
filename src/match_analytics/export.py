"""Writes a `MatchAnalysis` as the static files the web dashboard reads.

Per game, in `<out>/<game_id>/`:
- `meta.json`       players, periods, sampling, score
- `tracking.bin`    int16 little-endian, positions in decimetres, (frames, players + ball, 2),
                    `MISSING` where a player is off the pitch or the ball is not tracked
- `speed.bin`       uint8, smoothed speed in units of 0.05 m/s, (frames, players), 255 = missing
- `possession.bin`  uint8 per frame: 0 nobody, 1 home, 2 away
- `events.json`     compact event list for the replay ticker
- `stats.json`      everything the dashboard charts: team summary, players, timeline, shape,
                    pass networks, shots, heatmaps, insights
- `SOURCE.txt`      attribution, for sources whose licence asks for it
Plus `<out>/games.json`, the index of every game folder found in `<out>` (`write_index`).
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from . import config, insights
from .analysis import MatchAnalysis
from .clip import TEAMS
from .video import VIDEO_NOTE

MISSING = -32768
SPEED_UNIT = 0.05  # m/s per uint8 step
SPEED_MISSING = 255


def _clean(obj):
    """Make numpy / NaN values JSON-safe (NaN -> null)."""
    if isinstance(obj, dict):
        return {str(k): _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        f = float(obj)
        return None if math.isnan(f) or math.isinf(f) else round(f, 3)
    if isinstance(obj, np.bool_):
        return bool(obj)
    return obj


def _records(df: pd.DataFrame) -> list[dict]:
    return _clean(df.to_dict(orient="records"))


def encode_positions(xy: np.ndarray) -> np.ndarray:
    """Metres -> int16 decimetres with MISSING for NaN."""
    out = np.round(xy * 10)
    out = np.where(np.isnan(out), MISSING, out)
    return out.astype("<i2")


def decode_positions(raw: np.ndarray) -> np.ndarray:
    out = raw.astype(float) / 10
    out[raw == MISSING] = np.nan
    return out


def encode_speed(speed: np.ndarray) -> np.ndarray:
    q = np.round(speed / SPEED_UNIT)
    q = np.where(np.isnan(q), SPEED_MISSING, np.clip(q, 0, SPEED_MISSING - 1))
    return q.astype(np.uint8)


def heatmaps(a: MatchAnalysis, step: int = config.SHAPE_SAMPLE_STEP) -> dict:
    """Seconds spent per grid cell, attack-normalised (team attacks to the right)."""
    clip = a.clip
    frames = np.arange(0, clip.n_frames, step)
    xe = np.linspace(-config.HALF_LENGTH, config.HALF_LENGTH, config.HEATMAP_BINS_X + 1)
    ye = np.linspace(-config.HALF_WIDTH, config.HALF_WIDTH, config.HEATMAP_BINS_Y + 1)
    seconds_per_sample = step / clip.fps
    players, teams = {}, {}
    for team in TEAMS:
        cols = clip.team_columns(team)
        direction = clip.direction_per_frame(team)[frames][:, None]
        total = np.zeros((config.HEATMAP_BINS_Y, config.HEATMAP_BINS_X))
        for c in cols:
            x = clip.xy[frames, c, 0] * direction[:, 0]
            y = clip.xy[frames, c, 1] * direction[:, 0]
            ok = ~np.isnan(x)
            if not ok.any():
                continue
            h, _, _ = np.histogram2d(y[ok], x[ok], bins=[ye, xe])
            h *= seconds_per_sample
            players[clip.players.at[c, "player_id"]] = np.round(h, 1).tolist()
            if not clip.players.at[c, "is_gk"]:
                total += h
        teams[team] = np.round(total, 1).tolist()
    return {
        "bins_x": config.HEATMAP_BINS_X,
        "bins_y": config.HEATMAP_BINS_Y,
        "unit": "seconds",
        "players": players,
        "teams": teams,
    }


def build_stats(a: MatchAnalysis) -> dict:
    players = a.players.copy()
    if "position" not in players:  # optional in the Clip contract
        players["position"] = ""
    players["minutes"] = players["minutes"].round(1)
    zone_cols = [f"dist_{z[0]}_m" for z in config.SPEED_ZONES]
    keep = [
        "player_id",
        "team",
        "jersey",
        "position",
        "is_gk",
        "is_starter",
        "minutes",
        "distance_m",
        "distance_per90_m",
        "top_speed_kmh",
        "sprints",
        "hsr_m",
        *zone_cols,
        "passes",
        "pass_attempts",
        "pass_accuracy",
        "passes_received",
        "progressive_passes",
        "shots",
        "goals",
        "recoveries",
        "duels",
        "duels_won",
    ]
    shape_phase = {
        team: {phase: _clean(a.shape_phase.loc[(team, phase)].to_dict()) for phase in ("in", "out")}
        for team in TEAMS
    }
    jersey = dict(zip(a.players["player_id"], a.players["jersey"]))
    avg_pos = a.avg_positions.assign(jersey=a.avg_positions["player_id"].map(jersey))
    shots = a.shots.assign(jersey=a.shots["from_player"].map(jersey))
    spell_summary = (
        a.spells.groupby("team")["duration_s"]
        .describe(percentiles=[0.5])[["count", "mean", "50%", "max"]]
        .rename(columns={"50%": "median"})
    )
    return _clean(
        {
            "team": a.team,
            "players": _records(players[keep]),
            "shape_phase": shape_phase,
            "avg_positions": _records(avg_pos),
            "timeline": _records(a.timeline),
            "pass_networks": a.pass_networks,
            "shots": _records(shots),
            "heatmaps": heatmaps(a),
            "spells": _clean(spell_summary.to_dict(orient="index")),
            "momentum": _records(a.momentum),
            "key_events": [
                {**e, "sample": int(e["frame"] // config.WEB_SAMPLE_STEP)} for e in a.key_events
            ],
            "insights": insights.generate(a),
            "definitions": {
                "sprint_speed_kmh": config.SPRINT_SPEED * 3.6,
                "hsr_speed_kmh": config.HSR_SPEED * 3.6,
                "sprint_min_duration_s": config.SPRINT_MIN_DURATION,
                "top_speed_min_duration_s": config.TOP_SPEED_MIN_DURATION,
                "progressive_pass_m": config.PROGRESSIVE_PASS_METRES,
                "ppda_zone_fraction": config.PPDA_ZONE_FRACTION,
                "momentum_box_weight": config.MOMENTUM_BOX_WEIGHT,
                "attacking_third_m": config.PITCH_LENGTH / 3,
                "ball_fill_s": config.BALL_FILL_SECONDS,
                "speed_zones_kmh": [
                    [z[0], z[1] * 3.6, None if math.isinf(z[2]) else z[2] * 3.6]
                    for z in config.SPEED_ZONES
                ],
            },
        }
    )


def build_meta(a: MatchAnalysis, label: str, step: int, short: str | None = None) -> dict:
    clip = a.clip
    samples = np.arange(0, clip.n_frames, step)
    periods = []
    for p in clip.periods:
        idx = np.flatnonzero(clip.period[samples] == p)
        periods.append(
            {"period": p, "start": int(idx[0]), "end": int(idx[-1]), "start_minute": 45 * (p - 1)}
        )
    players = [
        {
            "id": r.player_id,
            "jersey": int(r.jersey),
            "team": r.team,
            "position": getattr(r, "position", "") or "",
            "gk": bool(r.is_gk),
            "starter": bool(r.is_starter),
            "index": i,
        }
        for i, r in enumerate(clip.players.itertuples(index=False))
    ]
    return _clean(
        {
            "game_id": clip.game_id,
            "label": label,
            "short_label": short or label,
            "source": clip.source,
            "teams": {
                t: {"name": clip.team_names[t], "full_name": clip.full_name(t)} for t in TEAMS
            },
            "missing_metrics": list(clip.missing_metrics),
            "fps": clip.fps / step,
            "step": step,
            "n_frames": len(samples),
            "source_frames": clip.n_frames,
            "n_players": len(players),
            "players": players,
            "periods": periods,
            "home_direction": clip.home_direction,
            "score": {t: a.team[t]["goals"] for t in TEAMS},
            "pitch": {"length": config.PITCH_LENGTH, "width": config.PITCH_WIDTH},
            "encoding": {
                "position_scale": 0.1,
                "missing": MISSING,
                "speed_unit": SPEED_UNIT,
                "speed_missing": SPEED_MISSING,
            },
        }
    )


def build_events(a: MatchAnalysis, step: int) -> list[list]:
    jersey = dict(zip(a.players["player_id"], a.players["jersey"]))
    rows = []
    for ev in a.clip.events.itertuples(index=False):
        rows.append(
            [
                int(ev.start_frame // step),
                int(ev.end_frame // step),
                ev.team,
                ev.type,
                ev.subtype,
                jersey.get(ev.from_player),
                jersey.get(ev.to_player),
                ev.start_x,
                ev.start_y,
                ev.end_x,
                ev.end_y,
            ]
        )
    return _clean(rows)


def source_note(a: MatchAnalysis) -> str | None:
    """Attribution text for a licensed source (CC BY asks for it next to redistributed data)."""
    src = a.clip.source
    if not src.get("license"):
        return None
    return (
        f"Derived from {src['name']} ({src['url']}), licensed under {src['license']} "
        f"({src.get('license_url', '')}).\n"
        "Changes: positions downsampled to 5 Hz and smoothed, events converted to this "
        "project's schema, metrics computed by this project.\n"
        f"Cite: {src.get('citation', '')}\n"
    )


def export_game(
    a: MatchAnalysis,
    out_dir: Path,
    label: str,
    step: int = config.WEB_SAMPLE_STEP,
    short: str | None = None,
) -> Path:
    clip = a.clip
    game_dir = out_dir / clip.game_id
    game_dir.mkdir(parents=True, exist_ok=True)
    samples = np.arange(0, clip.n_frames, step)

    positions = np.concatenate([clip.xy[samples], clip.ball[samples][:, None, :]], axis=1)
    encode_positions(positions).tofile(game_dir / "tracking.bin")
    encode_speed(a.speed[samples]).tofile(game_dir / "speed.bin")
    a.possession[samples].astype(np.uint8).tofile(game_dir / "possession.bin")

    files = {
        "meta.json": build_meta(a, label, step, short),
        "events.json": build_events(a, step),
        "stats.json": build_stats(a),
    }
    for name, payload in files.items():
        with (game_dir / name).open("w", encoding="utf-8") as fh:
            json.dump(payload, fh, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    note = source_note(a)
    if note:
        if (game_dir / "video.json").exists():  # highlight clips from `match_analytics video`
            note = note.rstrip("\n") + "\n" + VIDEO_NOTE + "\n"
        (game_dir / "SOURCE.txt").write_text(note, encoding="utf-8", newline="\n")
    return game_dir


def write_index(out_dir: Path, first: str = "soccertrack") -> list[dict]:
    """Index every exported game folder in `out_dir`, including ones built earlier and committed
    (the SoccerTrack match, whose raw data needs a login). Ids starting with `first` lead."""
    games = []
    for meta_path in sorted(out_dir.glob("*/meta.json")):
        with meta_path.open(encoding="utf-8") as fh:
            meta = json.load(fh)
        games.append(
            {
                "id": meta["game_id"],
                "label": meta["label"],
                "short_label": meta.get("short_label", meta["label"]),
                "path": f"{meta_path.parent.name}/",
                "score": meta["score"],
                "source": (meta.get("source") or {}).get("name", ""),
                "video": (meta_path.parent / "video.json").exists(),
            }
        )
    games.sort(key=lambda g: (not g["id"].startswith(first), g["id"]))
    with (out_dir / "games.json").open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(games, fh, indent=2, ensure_ascii=False)
    return games
