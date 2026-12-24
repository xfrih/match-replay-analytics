"""Builds notebooks/soccertrack_analysis.ipynb from the cells below and executes it.

Needs the SoccerTrack v2 files of match 117093 in data/soccertrack/117093/ (see README). Run:
    python notebooks/build_soccertrack_notebook.py
"""

from __future__ import annotations

from pathlib import Path

import nbformat
from nbconvert.preprocessors import ExecutePreprocessor

HERE = Path(__file__).resolve().parent

md = nbformat.v4.new_markdown_cell
code = nbformat.v4.new_code_cell

cells = [
    md("""# University of Tsukuba vs University of Tsukuba B: data quality and the comeback

This notebook analyses a real, named match from **SoccerTrack v2** (Scott et al., 2025, CC BY 4.0): the University of Tsukuba first team against its own
B team, played on 25 November 2023 and filmed by a fixed 4K panoramic camera. The dataset ships 25 Hz tracking of
every player and the ball, a per-frame possession status, and ball-action labels in 12 classes.

A new source is a data-quality problem before it is an analysis problem, so this notebook asks three questions:

1. **What has to be fixed before the data can be trusted?**
2. **Are the pass outcomes I infer from the labels right?** The labels have no outcome or receiver, so I derive
   them, then check them against an independent channel.
3. **How did Tsukuba B come back from 0–2 down?**"""),
    code("""import warnings
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from match_analytics import events, kinematics, soccertrack
from match_analytics.analysis import analyse
from match_analytics.insights import half_time_changes
from match_analytics.possession import CODES, NONE
from match_analytics.soccertrack import to_metres

warnings.filterwarnings("ignore", category=RuntimeWarning)
pd.set_option("display.precision", 1)
FOLDER = Path("..") / "data" / "soccertrack" / "117093"

COLORS = {"home": "#257de0", "away": "#f47230"}
NEUTRAL = "#666666"
plt.rcParams.update({
    "figure.dpi": 110, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": "#e7e7e7", "grid.linewidth": 0.8, "axes.edgecolor": "#c2c2c2",
    "axes.labelcolor": "#666666", "xtick.color": "#666666", "ytick.color": "#666666",
    "axes.titleweight": "bold", "axes.titlesize": 12, "lines.linewidth": 2, "font.size": 10,
})

clip = soccertrack.load_match("117093", FOLDER)
a = analyse(clip)
raw = soccertrack.read_tracking(soccertrack.files("117093", FOLDER)["tracking"])
NAMES = clip.team_names
print(f"{NAMES['home']} {a.team['home']['goals']}-{a.team['away']['goals']} {NAMES['away']}, "
      f"{clip.n_frames:,} frames, {len(clip.players)} players used")"""),
    md("## 1. What has to be fixed first"),
    code("""rows = []
for p in clip.periods:
    m = raw.period == p
    on = ~np.isnan(raw.xy[m][..., 0])
    rows.append({
        "half": p,
        "frames": int(m.sum()),
        "minutes": m.sum() / clip.fps / 60,
        "players_on_pitch_median": float(np.median(on.sum(axis=1))),
        "ball_tracked_%": 100 * (~np.isnan(raw.ball[m, 0])).mean(),
        "status_home_%": 100 * (raw.status[m] == CODES["home"]).mean(),
        "status_away_%": 100 * (raw.status[m] == CODES["away"]).mean(),
        "status_none_%": 100 * (raw.status[m] == NONE).mean(),
    })
pd.DataFrame(rows).set_index("half")"""),
    md("""Coverage is complete: 22 players and the ball in every frame of both halves, and a possession status for
each frame, so possession does not have to be rebuilt from the events.

### 1a. Positions are rounded to about 1 m

The raw positions are normalised to the pitch and rounded to two decimals, which is 1.05 m along the pitch and
0.68 m across. A player jogging at 3 m/s stays on the same value for about 9 frames and then jumps by a full
step. Differentiating that frame by frame gives 0 m/s, 0 m/s, ..., 26 m/s."""),
    code("""xy_raw = np.stack(to_metres(raw.xy[..., 0], raw.xy[..., 1]), axis=-1)
steps = np.abs(np.diff(raw.xy[:200, :, 0], axis=0))
print("distinct x steps between consecutive frames:", np.unique(np.round(steps[~np.isnan(steps)], 3)).tolist())

order = [raw.player_ids.index(pid) for pid in clip.players["player_id"]]
naive = kinematics.speed(kinematics.velocities(xy_raw[:, order], clip.period, clip.fps))
derived = kinematics.speed(kinematics.velocities(clip.xy, clip.period, clip.fps))  # positions smoothed 0.5 s
provider = clip.speed
on = ~np.isnan(clip.xy[..., 0])
dt = 1 / clip.fps

def summary(s):
    s = np.where(on, s, np.nan)
    per_player_top = [kinematics.sustained_top_speed(s[:, i]) * 3.6 for i in range(s.shape[1])]
    sprints = sum(
        kinematics.count_runs(np.nan_to_num(s[clip.period == p, i]) >= 7, clip.fps)
        for p in clip.periods for i in range(s.shape[1])
    )
    return {
        "total distance (km)": np.nansum(s) * dt / 1000,
        "HSR > 19.8 km/h (km)": np.nansum(np.where(s >= 5.5, s, 0)) * dt / 1000,
        "sprints": sprints,
        "median top speed (km/h)": float(np.median(per_player_top)),
    }

both = on & ~np.isnan(derived) & ~np.isnan(provider)
r = np.corrcoef(derived[both], provider[both])[0, 1]
table = pd.DataFrame({
    "naive: raw positions": summary(naive),
    "derived: positions smoothed 0.5 s": summary(derived),
    "provider speed channel": summary(provider),
}).T
print(f"per-frame correlation, derived vs provider speed: r = {r:.3f}")
table"""),
    code("""pid = clip.players.query("team == 'home' and jersey == 7").index[0]
top = int(np.nanargmax(np.where(clip.period == 1, provider[:, pid], -1)))
window = np.arange(top - 10 * clip.fps, top + 10 * clip.fps)
t = (window - window[0]) / clip.fps
raw_diff = np.hypot(*np.diff(xy_raw[:, order][window[0] - 1:window[-1] + 1, pid], axis=0).T) * clip.fps

fig, ax = plt.subplots(figsize=(9, 3.4))
ax.plot(t, raw_diff * 3.6, color="#c2c2c2", lw=1, label="raw frame-to-frame difference")
ax.plot(t, derived[window, pid] * 3.6, color=COLORS["away"], label="derived from smoothed positions")
ax.plot(t, provider[window, pid] * 3.6, color=COLORS["home"], label="provider speed channel")
ax.set(ylim=(0, 100), xlabel="seconds", ylabel="km/h",
       title=f"Tsukuba #7 around the first-half peak: the rounding makes raw differences unusable")
ax.legend(frameon=False, loc="upper right")
plt.tight_layout()"""),
    md("""**Finding.** A naive pipeline, which differences raw positions, drops samples above 12 m/s as glitches and
smooths, reports **0.0 km for every player**. Every real movement arrives as a single 26 m/s jump, the glitch
filter removes it, and only zeros remain. Smoothing the positions over 0.5 s *before* differentiating recovers
the movement: total distance is within about 1% of the provider's speed channel, and the two agree frame by
frame (r ≈ 0.97). Sprint counts are where they disagree most (252 against 281), because sprints are threshold
counts and smoothing shaves peaks.

The pipeline therefore uses the provider's speed for every physical metric and keeps the smoothed positions for
the replay and the team-shape metrics only.

### 1b. The labels run 1 second late in the first half

Each ball-action label has a frame number counted from the start of its half. If the clocks agree, the labelled
player should be next to the ball at that frame. Shifting the labels and measuring that distance finds the
offset."""),
    code("""curves = {}
col = {pid: i for i, pid in enumerate(clip.players["player_id"])}
labels = soccertrack.read_events(soccertrack.files("117093", FOLDER)["events"])
ball_raw = np.stack(to_metres(raw.ball[:, 0], raw.ball[:, 1]), axis=-1)
for p in clip.periods:
    lp = labels[(labels["period"] == p) & labels["player_id"].isin(col)]
    idx = np.flatnonzero(clip.period == p)
    frames, cols = lp["frame"].to_numpy(), lp["player_id"].map(col).to_numpy()
    dist = []
    for off in range(-50, 51):
        f = np.clip(idx[0] + frames + off, idx[0], idx[-1])
        dist.append(np.nanmedian(np.hypot(*(xy_raw[:, order][f, cols] - ball_raw[f]).T)))
    curves[p] = pd.Series(dist, index=range(-50, 51))

fig, ax = plt.subplots(figsize=(7, 3.2))
for p, colr in zip(clip.periods, (COLORS["home"], NEUTRAL)):
    ax.plot(curves[p].index, curves[p].values, color=colr, label=f"half {p}")
    best = curves[p].idxmin()
    ax.annotate(f"{best:+d} frames", (best, curves[p].min()), xytext=(4, 8), textcoords="offset points",
                color="#666666")
ax.set(xlabel="label shift (frames, 25 = 1 s)", ylabel="median distance to ball (m)",
       title="Labelled player to ball distance by clock shift")
ax.legend(frameon=False)
plt.tight_layout()
print("offsets used by the importer:", clip.source["event_offsets"])
print("median distance (m) with no shift:", {p: round(float(curves[p][0]), 2) for p in clip.periods},
      "| at the best shift:", {p: round(float(curves[p].min()), 2) for p in clip.periods})"""),
    md("""**Finding.** In the second half the labelled player is about 1 m from the ball at the labelled frame, so the
clocks agree. In the first half the minimum sits at **+25 frames**: the labels were made on a video that starts one
second after the tracking. Without the fix, every first-half event would be drawn a second early, with the
labelled player a median of almost 5 m from the ball. The importer estimates this offset per half instead of
hard-coding it.

### 1c. Teams are named by side, and the sides swap

Labels say `left` or `right`, not which team. Crossing that with each labelled player's team shows the swap."""),
    code("""team_of = dict(zip(clip.players["player_id"], clip.players["team"]))
player_team = labels["player_id"].map(team_of)
side_team = labels.set_index(["period", "team"]).index.map(soccertrack.side_teams(labels, team_of))
mismatch = player_team.notna() & (player_team.to_numpy() != np.asarray(side_team))
print("labels whose player is not on the side's team:", labels.loc[mismatch, "label"].value_counts().to_dict())
pd.crosstab([labels["period"], labels["team"]], player_team.fillna("no player"))"""),
    md("""`left` is the home team in the first half and the away team in the second. All nine disagreements are
`OUT` labels, where the side and the last player to touch the ball differ. The importer keeps the side and
drops the player for those."""),
    md("""## 2. Are the inferred pass outcomes right?

The labels say *pass*, not *complete pass to #9*. I call a pass complete when the next labelled action is by a
team-mate (who becomes the receiver) and lost otherwise. The provider's frame-by-frame possession status was not
used for that rule, so it is an independent check: after a complete pass the passer's team should still have the
ball, and after an interception the opponent should."""),
    code("""ev, poss = a.events, a.possession
opp_code = {"home": CODES["away"], "away": CODES["home"]}
rows = []
for lag_s in (0, 0.5, 1.0):
    lag = int(lag_s * clip.fps)
    for name, sel in {
        "complete pass": ev["type"] == "PASS",
        "inferred interception": (ev["type"] == "BALL LOST") & ev["subtype"].str.contains("INTERCEPTION"),
        "pass out of play": (ev["type"] == "BALL LOST") & ev["subtype"].str.endswith("OUT"),
    }.items():
        e = ev[sel]
        status = poss[np.clip(e["end_frame"].to_numpy() + lag, 0, clip.n_frames - 1)]
        rows.append({
            "after (s)": lag_s, "outcome": name, "n": len(e),
            "passer's team has it %": 100 * np.mean(status == e["team"].map(CODES).to_numpy()),
            "opponent has it %": 100 * np.mean(status == e["team"].map(opp_code).to_numpy()),
            "nobody %": 100 * np.mean(status == NONE),
        })
pd.DataFrame(rows).set_index(["outcome", "after (s)"]).sort_index()"""),
    md("""**Finding.** The inference holds up. At the receiver's touch, the provider gives the ball to the passer's team
for **96%** of the passes I call complete, and to the opponent for under 1%. For the interceptions I infer, the
status flips to the opponent within half a second in **73%** of cases and contradicts the rule in only 3%. The
rest are contested balls (status *nobody*). Every pass I call *out of play* is a dead ball in the status
channel.

The weak spot is timing. At the exact frame of an interception the status still shows the passer's team in a
third of cases, so the provider updates possession a few frames after the touch. Possession-based metrics
measured to the frame would inherit that lag."""),
    md("""## 3. How did Tsukuba B come back from 0–2?

Tsukuba led 2–0 at half-time and lost 2–3. The obvious explanation is the bench: count the changes each team
made at the break."""),
    code("""print({NAMES[t]: half_time_changes(clip, t) for t in ("home", "away")}, "changes at half-time")
goals = a.shots[a.shots["goal"]][["team", "minute"]].assign(team=lambda d: d["team"].map(NAMES))
goals.round(0)"""),
    code("""shot_period = clip.period[a.shots["start_frame"].to_numpy()]
rows = []
for p in clip.periods:
    m = clip.period == p
    e = ev[ev["period"] == p]
    minutes = m.sum() / clip.fps / 60
    for team in ("home", "away"):
        mine = e[e["team"] == team]
        passes = int((mine["type"] == "PASS").sum())
        attempts = passes + int(events.is_failed_pass(mine).sum())
        state = poss[m]
        rec = mine[mine["type"] == "RECOVERY"]
        shots = a.shots[(shot_period == p) & (a.shots["team"] == team)]
        shp = a.shape[(a.shape["period"] == p) & (a.shape["team"] == team)]
        rows.append({
            "half": p, "team": NAMES[team],
            "possession %": 100 * np.sum(state == CODES[team]) / np.sum(state != NONE),
            "pass accuracy %": 100 * passes / attempts,
            "final-third entries": int(((mine["type"] == "PASS") & (mine["end_xa"] > 52.5 / 3)
                                        & (mine["start_xa"] <= 52.5 / 3)).sum()),
            "shots": len(shots), "goals": int(shots["goal"].sum()),
            "PPDA": events.ppda(e, team, poss),
            "ball won, m from own goal": rec["start_xa"].mean() + 52.5,
            "def. line out of poss. (m)": shp.loc[shp["phase"] == "out", "def_line_m"].mean(),
            "team running (m/min)": np.nansum(a.speed[m][:, clip.team_columns(team)]) * dt / minutes,
        })
halves = pd.DataFrame(rows).set_index(["team", "half"]).sort_index()
halves.T"""),
    code("""tl = a.timeline[a.timeline["team"] == "away"].sort_values("bin")
x = tl["start_minute"] + 2.5
fig, ax = plt.subplots(figsize=(9, 3.4))
ax.axhline(50, color="#c2c2c2", lw=1)
ax.axvline(45, color="#c2c2c2", lw=1, ls="--")
ax.plot(x, tl["possession"] * 100, color=COLORS["away"], marker="o", ms=4)
for _, g in a.shots[a.shots["goal"]].iterrows():
    ax.scatter(g["minute"], 96, s=60, color=COLORS[g["team"]], zorder=3)
    ax.annotate(NAMES[g["team"]], (g["minute"], 96), xytext=(0, -14), textcoords="offset points",
                ha="center", color="#666666", fontsize=8)
ax.set(ylim=(0, 100), xlim=(0, 95), xlabel="match minute (5-minute windows)", ylabel="possession share (%)",
       title=f"{NAMES['away']}'s share of the ball, with goals marked at the top")
plt.tight_layout()"""),
    md("""**Finding.** Tsukuba B changed ten players at the break, Tsukuba four. Almost everything about the game
then turned:

- **Control.** Tsukuba B's share of the ball rose from 37% to 54%, its pass accuracy from 76% to 84%, and its
  entries into the final third from 9 to 22.
- **Pressing.** Tsukuba B's PPDA fell from 13.1 to 10.4 (more intense), and it won the ball about 8 m further from
  its own goal. Its defensive line out of possession moved up by more than 5 m. Tsukuba went the other way: its
  PPDA rose from 7.7 to 14.1.
- **Not running.** Tsukuba B's team running per minute barely changed (1,471 to 1,440 m). The fresh legs did not
  cover more ground; they played higher and kept the ball better.

**Caveat: game state.** A team leading 2–0 often drops deeper on purpose, and these numbers cannot separate that
from the effect of the substitutions. Tsukuba's own lower line and weaker press are consistent with both. This
is one match, so it is a description of what happened, not evidence that mass substitutions work.

## Conclusions

- **The data needed three fixes before any analysis:** speed from the provider channel (the rounded positions
  turn a naive pipeline's distances to zero), a one-second clock offset on first-half labels, and a per-half
  side-to-team mapping. Each is detected from the data, not hard-coded.
- **Inferred pass outcomes are reliable:** 96% of complete passes and 73% of interceptions agree with the
  provider's independent possession channel, with 3% contradicting.
- **The comeback was about control and pressing height, not running:** after ten half-time changes, Tsukuba B
  had more of the ball, passed better, won it higher and entered the final third more than twice as often.

**Limitations.** One match between two squads of the same university. Pass receivers and interceptions are
inferred, and shots on target, duels and cards are not labelled. PPDA here counts tackles, blocks and inferred
interceptions only, so it is comparable between halves of this match but not with PPDA from other providers."""),
]

nb = nbformat.v4.new_notebook(cells=cells, metadata={
    "kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"},
    "language_info": {"name": "python"},
})

if __name__ == "__main__":
    ExecutePreprocessor(timeout=900, kernel_name="python3").preprocess(nb, {"metadata": {"path": str(HERE)}})
    out = HERE / "soccertrack_analysis.ipynb"
    nbformat.write(nb, out)
    print(f"wrote {out}")
