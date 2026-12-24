"""Constants shared by the whole pipeline. Every threshold used in a metric lives here."""

from __future__ import annotations

# Pitch (the SoccerTrack v2 metadata gives 105 x 68 m; the importer checks it).
PITCH_LENGTH = 105.0
PITCH_WIDTH = 68.0
HALF_LENGTH = PITCH_LENGTH / 2
HALF_WIDTH = PITCH_WIDTH / 2

# Tracking frequency of the raw data.
FPS = 25

# Kinematics.
MAX_PLAUSIBLE_SPEED = 12.0  # m/s; faster raw samples are tracking glitches -> NaN
SMOOTHING_WINDOW = 13  # frames (0.52 s) centred rolling mean; 7 frames left 40+ km/h glitches
SPRINT_SPEED = 7.0  # m/s (25.2 km/h)
HSR_SPEED = 5.5  # m/s (19.8 km/h), high-speed running
SPRINT_MIN_DURATION = 1.0  # seconds above SPRINT_SPEED to count as one sprint
TOP_SPEED_MIN_DURATION = 0.5  # top speed = fastest speed held at least this long

# Speed zones: (label, lower bound inclusive m/s, upper bound exclusive m/s)
SPEED_ZONES: list[tuple[str, float, float]] = [
    ("walk", 0.0, 2.0),
    ("jog", 2.0, 4.0),
    ("run", 4.0, HSR_SPEED),
    ("hsr", HSR_SPEED, SPRINT_SPEED),
    ("sprint", SPRINT_SPEED, float("inf")),
]

# Team-shape sampling (computing a convex hull for every 25 Hz frame is wasteful).
SHAPE_SAMPLE_STEP = 5  # every 5th frame -> 5 Hz

# Web export.
WEB_SAMPLE_STEP = 5  # 25 Hz -> 5 Hz, the browser interpolates between samples
TIMELINE_BIN_MINUTES = 5

# Heatmap grid (attack-normalised, team always attacks to +x).
HEATMAP_BINS_X = 21  # 5 m
HEATMAP_BINS_Y = 14  # ~4.9 m

# Pressing (PPDA): the pressing team's zone is the opponent's own 60 % of the pitch.
PPDA_ZONE_FRACTION = 0.6

# Passing.
PROGRESSIVE_PASS_METRES = 10.0  # pass moves the ball >= 10 m towards the opponent goal
PASS_NETWORK_MIN_PASSES = 3  # only draw links with at least this many passes

# BALL LOST subtypes that are *not* a failed pass attempt (used for pass accuracy).
NON_PASS_BALL_LOST = (
    "THEFT",
    "FORCED",
    "OFFSIDE",
    "END HALF",
    "WOODWORK",
    "REFEREE HIT",
    "HAND BALL",
)

# Match overview (overview.py).
PENALTY_BOX_DEPTH = 16.5  # metres from the goal line
PENALTY_BOX_HALF_WIDTH = 20.16  # metres either side of the centre line
BALL_FILL_SECONDS = 3.0  # ball gaps up to this long keep the last tracked position
MOMENTUM_BOX_WEIGHT = 2.0  # a second of possession in the box counts this many times
TRACKING_GAP_SECONDS = 5.0  # shorter absences do not split a player's stint on the pitch
SUB_PAIR_SECONDS = 60.0  # an on and an off of the same team this close are one substitution
CORNER_TOLERANCE_METRES = 4.0  # inferred corners (SoccerTrack): restart this close to a flag

# Insights: a team changing at least this many players at the break gets a half-time finding.
HALF_TIME_CHANGES_INSIGHT = 3
