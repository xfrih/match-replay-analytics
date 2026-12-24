"""The `Clip`: the one data contract every importer produces and every metric consumes.

Coordinates are metres with the origin at the centre spot, +x towards the right-hand goal
and +y towards the top touchline. A player who is not on the pitch has NaN coordinates.

Anything that can produce a `Clip` (the SoccerTrack v2 importer today, a video extractor later)
gets every metric, the replay and the dashboard for free. A source with a better channel than
the one the pipeline derives (provider possession or speed) passes it in the optional fields.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

TEAMS = ("home", "away")


def other(team: str) -> str:
    return "away" if team == "home" else "home"


@dataclass
class Clip:
    game_id: str
    fps: int
    period: np.ndarray  # (n_frames,) int, 1 or 2
    time_s: np.ndarray  # (n_frames,) seconds since kick-off of the first half (raw clock)
    players: pd.DataFrame  # one row per player, ordered like the 2nd axis of `xy`
    xy: np.ndarray  # (n_frames, n_players, 2) float, metres
    ball: np.ndarray  # (n_frames, 2) float, metres
    events: pd.DataFrame  # one row per event, frames are indices into the arrays above
    # +1 if the home team attacks towards +x in that period, else -1
    home_direction: dict[int, int] = field(default_factory=dict)
    # Short names for text and charts, full names for titles.
    team_names: dict[str, str] = field(default_factory=lambda: {"home": "Home", "away": "Away"})
    team_full_names: dict[str, str] | None = None
    # Provider channels, used instead of the derived ones when a source has them:
    possession: np.ndarray | None = None  # (n_frames,) uint8, 0 nobody / 1 home / 2 away
    speed: np.ndarray | None = None  # (n_frames, n_players) m/s
    # Provenance shown in the dashboard: name, url, license, citation, method notes.
    source: dict = field(default_factory=dict)
    # Metric keys the source cannot provide (exported as null, shown as unavailable).
    missing_metrics: tuple[str, ...] = ()

    # ------------------------------------------------------------------ basics
    @property
    def n_frames(self) -> int:
        return self.xy.shape[0]

    @property
    def periods(self) -> list[int]:
        return sorted(int(p) for p in np.unique(self.period))

    def team_columns(self, team: str) -> np.ndarray:
        """Indices (into the player axis) of every player of `team`."""
        return np.flatnonzero(self.players["team"].to_numpy() == team)

    def direction(self, team: str, period: int) -> int:
        """+1 if `team` attacks towards +x in `period`, else -1."""
        d = self.home_direction[int(period)]
        return d if team == "home" else -d

    def direction_per_frame(self, team: str) -> np.ndarray:
        """(n_frames,) array of +1/-1: attacking direction of `team` at each frame."""
        out = np.ones(self.n_frames, dtype=np.int8)
        for p in self.periods:
            out[self.period == p] = self.direction(team, p)
        return out

    def period_start_frame(self, period: int) -> int:
        return int(np.flatnonzero(self.period == period)[0])

    def match_minute(self) -> np.ndarray:
        """Minute on the match clock: second half restarts at 45:00."""
        minute = np.empty(self.n_frames, dtype=float)
        for p in self.periods:
            mask = self.period == p
            t0 = self.time_s[mask][0]
            minute[mask] = (self.time_s[mask] - t0) / 60.0 + 45.0 * (p - 1)
        return minute

    def player_index(self) -> dict[str, int]:
        return {pid: i for i, pid in enumerate(self.players["player_id"])}

    def full_name(self, team: str) -> str:
        return (self.team_full_names or self.team_names)[team]
