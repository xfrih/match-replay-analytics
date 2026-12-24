"""Video layer for SoccerTrack v2 matches: camera calibration, video-to-tracking sync, a virtual
broadcast camera that follows the ball, and short highlight clips for the web replay.

Inputs, in the match folder next to the tracking files (see README for the download):
- `<id>_panorama_1st_half.mp4`, `<id>_panorama_2nd_half.mp4`: a fixed 4096 x 1080 panorama at
  25 fps.
- `<id>_keypoints.json`: panorama pixels of 65 pitch-line points, keyed by metres from the corner
  on the far touchline at the left.
- `<id>_camera_intrinsics.npz`: fisheye intrinsics `K`, `D` and the undistorted camera matrix
  `Knew`. Read with `allow_pickle=False` and only those keys: the file also holds pickled object
  arrays, which are never loaded.

Calibration (pitch metres -> panorama pixels) has three layers:
1. Fisheye model: a homography takes the pitch to the undistorted image (fitted on the undistorted
   keypoints) and the provider's fisheye intrinsics distort that into the panorama.
2. Keypoint residual: a smoothed thin-plate spline of what layer 1 misses at the keypoints.
3. Tracking residual: the provider's positions sit up to ~20 px from the players' feet in the
   panorama, in a smooth pattern. A cubic polynomial field is fitted to player feet detected by
   background subtraction and matched to the tracked positions, on half of the sampled frames,
   and validated on the other half. Fitted on one half of the match, it also holds on the other.

Sync: a half's video can start after its tracking. The offset is the frame shift that puts the
most tracked players within `HIT_PX` of a detected player.

The heavy dependencies (OpenCV, SciPy, the ffmpeg binary from imageio-ffmpeg) are imported inside
the functions that need them, so the rest of the pipeline runs without them.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from . import config

FRAME_W, FRAME_H = 4096, 1080
VIDEO_FPS = 25
HALVES = {1: "1st", 2: "2nd"}

# Calibration and sync.
KEYPOINT_SMOOTHING = 50.0  # thin-plate spline smoothing of the keypoint residual (layer 2)
POLY_DEGREE = 3  # tracking residual field (layer 3)
MATCH_PX = 25  # a detection further than this from a tracked player is not its pair
HIT_PX = 10  # "on the player" for the sync score and the validation
MAX_SYNC_OFFSET = 60  # frames searched either way
SYNC_SAMPLES = 120  # frames sampled per half for detection

# Virtual camera.
VIEW_METRES = 42.0  # length of pitch the camera shows around the ball, at the ball's depth
MIN_VIEW_PX, MAX_VIEW_PX = 960, 1920  # window width in panorama pixels (16:9)
ASPECT = 16 / 9
PAN_SIGMA_S = 0.8  # centred Gaussian smoothing of the pan, seconds
ZOOM_SIGMA_S = 2.0
BALL_MARGIN = (
    0.3  # near the black panorama corners the ball stays this far (of the height) from an edge
)
CORNER_MIN_VIEW_PX = 720  # the camera may zoom in this far near a corner

# Lookup table shipped to the browser: metres (clip frame) -> panorama pixels.
LUT_X = (-56, 56)
LUT_Y = (-37, 37)
LUT_STEP = 1.0

# Highlights.
CLIP_SIZE = (1280, 720)
CLIP_CRF = 29
CLIP_BEFORE_S = 12.0
CLIP_AFTER_S = 6.0
CHANCES = 3  # closest non-scoring shots added after the goals


# --------------------------------------------------------------------------- files
def video_files(match_id: str | int, folder: Path) -> dict[int, Path]:
    """Panorama video per period (only the halves present on disk)."""
    m = str(match_id)
    paths = {p: folder / f"{m}_panorama_{h}_half.mp4" for p, h in HALVES.items()}
    return {p: path for p, path in paths.items() if path.exists()}


def read_keypoints(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """(metres from the far-left corner, panorama pixels), both (k, 2)."""
    with path.open(encoding="utf-8") as fh:
        raw = json.load(fh)
    metres = np.array([[float(v) for v in key.strip("()").split(",")] for key in raw])
    pixels = np.array(list(raw.values()), dtype=float)
    return metres, pixels


def read_intrinsics(path: Path) -> dict[str, np.ndarray]:
    """K, D and Knew only. allow_pickle=False refuses the pickled arrays in the same file."""
    with np.load(path, allow_pickle=False) as npz:
        return {k: np.asarray(npz[k], dtype=float) for k in ("K", "D", "Knew")}


def to_corner_frame(xy: np.ndarray) -> np.ndarray:
    """Clip metres (centre origin, +y up) -> metres from the far-left corner (+y towards the
    camera), the frame of the keypoints."""
    xy = np.asarray(xy, dtype=float)
    return np.stack([xy[..., 0] + config.HALF_LENGTH, config.HALF_WIDTH - xy[..., 1]], axis=-1)


def poly_features(xy: np.ndarray, degree: int = POLY_DEGREE) -> np.ndarray:
    """Monomials of the normalised clip coordinates up to `degree`, (n, terms)."""
    x = xy[:, 0] / config.HALF_LENGTH
    y = xy[:, 1] / config.HALF_WIDTH
    return np.stack([x**i * y**j for i in range(degree + 1) for j in range(degree + 1 - i)], 1)


# --------------------------------------------------------------------------- camera model
class CameraModel:
    """Pitch (clip metres) -> panorama pixels. See the module docstring for the three layers."""

    def __init__(self, keypoints_m: np.ndarray, keypoints_px: np.ndarray, intrinsics: dict):
        import cv2
        from scipy.interpolate import RBFInterpolator

        self.K, self.D, self.Knew = intrinsics["K"], intrinsics["D"], intrinsics["Knew"]
        pts = np.ascontiguousarray(keypoints_px, dtype=np.float64).reshape(-1, 1, 2)
        und = cv2.fisheye.undistortPoints(pts, self.K, self.D, P=self.Knew).reshape(-1, 2)
        self.H, _ = cv2.findHomography(keypoints_m, und, 0)
        resid = keypoints_px - self._fisheye(keypoints_m)
        self._kp = RBFInterpolator(
            keypoints_m, resid, kernel="thin_plate_spline", smoothing=KEYPOINT_SMOOTHING
        )
        self.poly = np.zeros((poly_features(np.zeros((1, 2))).shape[1], 2))
        self.keypoints_m, self.keypoints_px = keypoints_m, keypoints_px

    @classmethod
    def from_folder(cls, match_id: str | int, folder: Path) -> CameraModel:
        m = str(match_id)
        kp_m, kp_px = read_keypoints(folder / f"{m}_keypoints.json")
        return cls(kp_m, kp_px, read_intrinsics(folder / f"{m}_camera_intrinsics.npz"))

    def _fisheye(self, corner_m: np.ndarray) -> np.ndarray:
        import cv2

        h = np.c_[corner_m, np.ones(len(corner_m))] @ self.H.T
        und = h[:, :2] / h[:, 2:]
        norm = (np.c_[und, np.ones(len(und))] @ np.linalg.inv(self.Knew).T)[:, :2]
        # contiguous copy: OpenCV misreads the strides of a column slice
        pts = np.ascontiguousarray(norm, dtype=np.float64).reshape(-1, 1, 2)
        out = cv2.fisheye.distortPoints(pts, self.K, self.D)
        return out.reshape(-1, 2)

    def base(self, xy: np.ndarray) -> np.ndarray:
        """Layers 1 + 2 for (n, 2) clip metres."""
        c = to_corner_frame(xy)
        return self._fisheye(c) + self._kp(c)

    def project(self, xy: np.ndarray) -> np.ndarray:
        """All three layers; NaN in, NaN out."""
        xy = np.asarray(xy, dtype=float).reshape(-1, 2)
        out = np.full_like(xy, np.nan)
        ok = ~np.isnan(xy).any(axis=1)
        if ok.any():
            out[ok] = self.base(xy[ok]) + poly_features(xy[ok]) @ self.poly
        return out

    def keypoint_error(self) -> np.ndarray:
        """Pixel error of layers 1 + 2 at the keypoints (layer 2 smooths, so not zero)."""
        c = self.keypoints_m
        return np.hypot(*(self._fisheye(c) + self._kp(c) - self.keypoints_px).T)

    def lut(self) -> tuple[np.ndarray, dict]:
        """(ny, nx, 2) float32 pixel grid over the pitch plus margin, and its description."""
        xs = np.arange(LUT_X[0], LUT_X[1] + LUT_STEP / 2, LUT_STEP)
        ys = np.arange(LUT_Y[0], LUT_Y[1] + LUT_STEP / 2, LUT_STEP)
        gx, gy = np.meshgrid(xs, ys)
        px = self.project(np.c_[gx.ravel(), gy.ravel()]).reshape(len(ys), len(xs), 2)
        spec = {"x0": LUT_X[0], "y0": LUT_Y[0], "step": LUT_STEP, "nx": len(xs), "ny": len(ys)}
        return px.astype("<f4"), spec


# --------------------------------------------------------------------------- detection
def background(video: Path, count: int = 31) -> np.ndarray:
    """Median of `count` frames spread over the video: the empty pitch (the camera is fixed)."""
    import cv2

    cap = cv2.VideoCapture(str(video))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    frames = []
    for f in np.linspace(300, n - 300, count).astype(int):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(f))
        ok, img = cap.read()
        if ok:
            frames.append(img)
    cap.release()
    return np.median(np.stack(frames), axis=0).astype(np.uint8)


def detect_feet(frame: np.ndarray, bg: np.ndarray) -> np.ndarray:
    """Bottom-centre pixel of every person-shaped foreground blob, (k, 2)."""
    import cv2

    diff = cv2.absdiff(frame, bg).astype(np.int16).sum(axis=2)
    mask = (diff > 60).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 3), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    feet = [
        (x + w / 2, y + h)
        for x, y, w, h, area in stats[1:]
        if area >= 30 and 10 <= h <= 160 and w <= 1.2 * h and 100 < y + h < FRAME_H - 80
    ]
    return np.array(feet, dtype=float).reshape(-1, 2)


def sample_detections(
    video: Path, count: int = SYNC_SAMPLES, seed: int = 0
) -> dict[int, np.ndarray]:
    """Detected feet for `count` random frames of one half's video: {video frame: (k, 2)}."""
    import cv2

    bg = background(video)
    cap = cv2.VideoCapture(str(video))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    rng = np.random.default_rng(seed)
    out = {}
    margin = min(1500, n // 10)
    for f in np.sort(rng.choice(np.arange(margin, n - margin), count, replace=False)):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(f))
        ok, img = cap.read()
        if ok:
            out[int(f)] = detect_feet(img, bg)
    cap.release()
    return out


def frame_count(video: Path) -> int:
    import cv2

    cap = cv2.VideoCapture(str(video))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    return n


# --------------------------------------------------------------------------- matching
def match_frame(
    projected: np.ndarray, detected: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Optimal one-to-one pairing of tracked (projected) players and detections.
    Returns (index into projected, index into detected, pixel distance) per pair."""
    from scipy.optimize import linear_sum_assignment

    ok = ~np.isnan(projected[:, 0])
    if not ok.any() or not len(detected):
        empty = np.array([], dtype=int)
        return empty, empty, np.array([])
    p = projected[ok]
    d = np.hypot(p[:, None, 0] - detected[None, :, 0], p[:, None, 1] - detected[None, :, 1])
    rows, cols = linear_sum_assignment(np.minimum(d, 2 * MATCH_PX))
    return np.flatnonzero(ok)[rows], cols, d[rows, cols]


@dataclass
class Pairs:
    xy: np.ndarray  # (n, 2) tracked clip metres
    residual: np.ndarray  # (n, 2) detection - projection, pixels
    distance: np.ndarray  # (n,) pixels
    frame: np.ndarray  # (n,) video frame


def collect_pairs(
    model: CameraModel,
    tracks: np.ndarray,
    detections: dict[int, np.ndarray],
    offset: int,
    frames: list[int] | None = None,
    project=None,
) -> Pairs:
    """Pairs for one half. `tracks` is (n_frames_of_half, players, 2) clip metres, indexed by
    tracking frame; video frame f shows tracking frame f + offset."""
    project = project or model.project
    xs, rs, ds, fs = [], [], [], []
    for f in frames if frames is not None else sorted(detections):
        k = f + offset
        if not 0 <= k < len(tracks):
            continue
        t = tracks[k]
        px = project(t)
        det = detections[f]
        for i, j, d in zip(*match_frame(px, det)):
            xs.append(t[i])
            rs.append(det[j] - px[i])
            ds.append(d)
            fs.append(f)
    return Pairs(
        np.array(xs).reshape(-1, 2), np.array(rs).reshape(-1, 2), np.array(ds), np.array(fs)
    )


def hit_rate(pairs: Pairs) -> float:
    return float(np.mean(pairs.distance < HIT_PX)) if len(pairs.distance) else 0.0


def estimate_offset(
    model: CameraModel, tracks: np.ndarray, detections: dict[int, np.ndarray], project=None
) -> tuple[int, dict[int, float]]:
    """Frame offset (video frame f shows tracking frame f + offset) with the best hit rate:
    a coarse scan every 4 frames, then every frame around the best."""
    scores: dict[int, float] = {}

    def score(off: int) -> float:
        if off not in scores:
            scores[off] = hit_rate(collect_pairs(model, tracks, detections, off, project=project))
        return scores[off]

    coarse = max(range(-MAX_SYNC_OFFSET, MAX_SYNC_OFFSET + 1, 4), key=score)
    best = max(range(coarse - 3, coarse + 4), key=score)
    return best, dict(sorted(scores.items()))


def fit_poly(pairs: Pairs, max_px: float) -> np.ndarray:
    """Least-squares residual field from pairs closer than `max_px`."""
    keep = pairs.distance < max_px
    coef, *_ = np.linalg.lstsq(poly_features(pairs.xy[keep]), pairs.residual[keep], rcond=None)
    return coef


def fit_correction(
    model: CameraModel,
    tracks: dict[int, np.ndarray],
    detections: dict[int, dict[int, np.ndarray]],
    offsets: dict[int, int],
    train: dict[int, list[int]],
    iterations: int = 4,
) -> np.ndarray:
    """Iterate pairing and fitting (with a shrinking pairing radius) on the training frames.
    Sets and returns `model.poly`."""
    model.poly = np.zeros_like(model.poly)
    for it in range(iterations):
        pairs = [
            collect_pairs(model, tracks[p], detections[p], offsets[p], train[p]) for p in tracks
        ]
        merged = Pairs(
            np.concatenate([q.xy for q in pairs]),
            np.concatenate([q.residual for q in pairs]),
            np.concatenate([q.distance for q in pairs]),
            np.concatenate([q.frame for q in pairs]),
        )
        model.poly = model.poly + fit_poly(merged, MATCH_PX - 4 * it)
    return model.poly


def accuracy(pairs: Pairs) -> dict:
    d = pairs.distance
    close = d[d < MATCH_PX]
    return {
        "pairs": int(len(d)),
        "within_10px": round(float(np.mean(d < 10)), 3),
        "within_15px": round(float(np.mean(d < 15)), 3),
        "median_px_matched": round(float(np.median(close)), 2) if len(close) else None,
    }


@dataclass
class Calibration:
    model: CameraModel
    offsets: dict[int, int]
    report: dict


def calibrate(
    model: CameraModel,
    tracks: dict[int, np.ndarray],
    detections: dict[int, dict[int, np.ndarray]],
) -> Calibration:
    """Sync offsets + tracking residual field, with held-out and cross-half validation."""
    periods = sorted(tracks)
    split = {p: sorted(detections[p]) for p in periods}
    train = {p: split[p][::2] for p in periods}
    test = {p: split[p][1::2] for p in periods}

    base_offsets = {
        p: estimate_offset(model, tracks[p], detections[p], model.base)[0] for p in periods
    }
    fit_correction(model, tracks, detections, base_offsets, train)
    offsets, scans = {}, {}
    for p in periods:
        offsets[p], scans[p] = estimate_offset(model, tracks[p], detections[p])
    poly = fit_correction(model, tracks, detections, offsets, train)

    held_base = {
        p: accuracy(collect_pairs(model, tracks[p], detections[p], offsets[p], test[p], model.base))
        for p in periods
    }
    held = {
        p: accuracy(collect_pairs(model, tracks[p], detections[p], offsets[p], test[p]))
        for p in periods
    }
    cross = {}
    if len(periods) == 2:  # fit on one half only, score the other
        for p, q in (periods, periods[::-1]):
            fit_correction(model, {p: tracks[p]}, {p: detections[p]}, offsets, {p: split[p]})
            cross[f"fit_{p}_test_{q}"] = accuracy(
                collect_pairs(model, tracks[q], detections[q], offsets[q])
            )
    model.poly = poly
    report = {
        "keypoint_error_px": {
            "median": round(float(np.median(model.keypoint_error())), 2),
            "max": round(float(model.keypoint_error().max()), 2),
        },
        "offsets": {str(p): offsets[p] for p in periods},
        "offset_scan": {
            str(p): {str(k): round(v, 3) for k, v in scans[p].items()} for p in periods
        },
        "held_out_without_correction": {str(p): v for p, v in held_base.items()},
        "held_out": {str(p): v for p, v in held.items()},
        "cross_half": cross,
    }
    return Calibration(model, offsets, report)


# --------------------------------------------------------------------------- virtual camera
def _gaussian(values: np.ndarray, period: np.ndarray, sigma_frames: float) -> np.ndarray:
    from scipy.ndimage import gaussian_filter1d

    out = np.empty_like(values)
    for p in np.unique(period):
        m = period == p
        out[m] = gaussian_filter1d(values[m], sigma_frames, axis=0, mode="nearest")
    return out


def valid_band(
    frame: np.ndarray, threshold: int = 12, margin: int = 4
) -> tuple[np.ndarray, np.ndarray]:
    """First and last lit row of every column of the panorama (its corners are pure black),
    median-filtered and pulled in by `margin` pixels."""
    from scipy.ndimage import median_filter

    lit = frame.max(axis=2) > threshold
    rows = np.arange(lit.shape[0])[:, None]
    top = np.where(lit, rows, lit.shape[0]).min(axis=0).astype(float)
    bottom = np.where(lit, rows, -1).max(axis=0).astype(float)
    return median_filter(top, 31) + margin, median_filter(bottom, 31) - margin


def camera_path(
    model: CameraModel,
    ball: np.ndarray,
    period: np.ndarray,
    fps: int,
    band: tuple[np.ndarray, np.ndarray] | None = None,
) -> np.ndarray:
    """Window (centre x, centre y, width) in panorama pixels per frame: centred on the ball,
    zoomed so about VIEW_METRES of pitch fit at the ball's depth, smoothed like a camera
    operator would pan (centred Gaussian, so it anticipates by a fraction of a second).

    With `band` (`valid_band`), the window avoids the black corners of the panorama: it zooms in
    until it fits the picture with the ball at least BALL_MARGIN of the height from the top and
    bottom edges, then moves up or down inside that range."""
    ball = pd.DataFrame(ball).ffill().bfill().to_numpy()
    lo = [-config.HALF_LENGTH - 3, -config.HALF_WIDTH - 3]
    hi = [config.HALF_LENGTH + 3, config.HALF_WIDTH + 3]
    ball = np.clip(ball, lo, hi)
    target = model.project(ball)
    step = np.array([0.5, 0.0])
    px_per_m = np.hypot(*(model.project(ball + step) - model.project(ball - step)).T)
    width = np.clip(VIEW_METRES * px_per_m, MIN_VIEW_PX, MAX_VIEW_PX)
    centre = _gaussian(target, period, PAN_SIGMA_S * fps)
    width = _gaussian(width, period, ZOOM_SIGMA_S * fps)
    cx, cy = centre[:, 0], centre[:, 1]
    if band is not None:
        top, bottom = band
        for _ in range(3):  # zoom in until the window fits the picture around the ball
            x0 = np.clip(cx - width / 2, 0, FRAME_W - 1).astype(int)
            x1 = np.clip(cx + width / 2, 0, FRAME_W - 1).astype(int)
            need_top = np.maximum(top[x0], top[x1])
            need_bottom = np.minimum(bottom[x0], bottom[x1])
            room = np.minimum(cy - need_top, need_bottom - cy) / BALL_MARGIN
            max_h = np.minimum(room, need_bottom - need_top)
            width = np.clip(np.minimum(width, max_h * ASPECT), CORNER_MIN_VIEW_PX, None)
        width = _gaussian(width, period, ZOOM_SIGMA_S / 2 * fps)
        height = width / ASPECT
        free = np.clip(cy, need_top + height / 2, need_bottom - height / 2)
        cy = np.clip(free, cy - (0.5 - BALL_MARGIN) * height, cy + (0.5 - BALL_MARGIN) * height)
        cy = _gaussian(cy, period, 0.4 * fps)
    height = width / ASPECT
    cx = np.clip(cx, width / 2, FRAME_W - width / 2)
    cy = np.clip(cy, height / 2, FRAME_H - height / 2)
    return np.stack([cx, cy, width], axis=1)


def window_at(samples: np.ndarray, s: float) -> np.ndarray:
    """Linear interpolation of 5 Hz camera samples at fractional sample `s` (the browser does
    the same, so a baked clip and its overlay use one window)."""
    k = int(np.clip(np.floor(s), 0, len(samples) - 1))
    k2 = min(k + 1, len(samples) - 1)
    f = s - k
    return samples[k] + (samples[k2] - samples[k]) * f


def crop_matrix(window: np.ndarray, size: tuple[int, int] = CLIP_SIZE) -> np.ndarray:
    """Affine map panorama pixels -> clip pixels for a (cx, cy, w) window."""
    cx, cy, w = window
    s = size[0] / w
    return np.array([[s, 0, -(cx - w / 2) * s], [0, s, -(cy - w / ASPECT / 2) * s]])


# --------------------------------------------------------------------------- highlights
@dataclass
class Highlight:
    id: str
    kind: str  # "goal" | "chance"
    team: str
    period: int
    minute: float
    jersey: int | None
    focus: int  # tracking frame (25 Hz, whole match) of the shot
    start: int  # first tracking frame of the clip
    end: int  # last tracking frame (inclusive)


def select_highlights(
    shots: pd.DataFrame, period: np.ndarray, fps: int, chances: int = CHANCES
) -> list[Highlight]:
    """Every goal, then the `chances` closest-range shots that did not score, without overlaps.
    `shots` is `events.shots_table` (with a `jersey` column)."""
    before, after = int(CLIP_BEFORE_S * fps), int(CLIP_AFTER_S * fps)
    picked: list[Highlight] = []

    def window(frame: int) -> tuple[int, int]:
        p = period[frame]
        idx = np.flatnonzero(period == p)
        return max(int(idx[0]), frame - before), min(int(idx[-1]), frame + after)

    def overlaps(a: int, b: int) -> bool:
        return any(a <= h.end and b >= h.start for h in picked)

    goals = shots[shots["goal"]].sort_values("start_frame")
    others = shots[~shots["goal"]].sort_values("distance_m")
    for kind, rows, limit in (("goal", goals, len(goals)), ("chance", others, chances)):
        added = 0
        for r in rows.itertuples(index=False):
            if added >= limit:
                break
            start, end = window(int(r.start_frame))
            if overlaps(start, end):
                continue
            jersey = getattr(r, "jersey", None)
            picked.append(
                Highlight(
                    id=f"{kind}-{int(r.start_frame)}",
                    kind=kind,
                    team=r.team,
                    period=int(period[int(r.start_frame)]),
                    minute=round(float(r.minute), 2),
                    jersey=None if jersey is None or pd.isna(jersey) else int(jersey),
                    focus=int(r.start_frame),
                    start=start,
                    end=end,
                )
            )
            added += 1
    return sorted(picked, key=lambda h: h.start)


def ffmpeg_exe() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


STREAM_START = re.compile(r"Video:.*\bstart (-?\d+(?:\.\d+)?)")


def parse_stream_start(ffmpeg_info: str) -> float:
    """Start time (s) of the first video stream in `ffmpeg -i` output; 0 when not given."""
    for line in ffmpeg_info.splitlines():
        if "Video:" in line:
            m = STREAM_START.search(line)
            return float(m.group(1)) if m else 0.0
    return 0.0


def stream_start(path: Path) -> float:
    """Presentation time of the first video frame. A browser shows frame f at this time + f / fps,
    while OpenCV (and this module's frame counts) start at frame 0. The 117093 first-half
    panorama starts at 1.0 s, exactly its 25-frame sync offset; the second half starts at 0."""
    info = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-i", str(path)], capture_output=True, text=True
    ).stderr
    return parse_stream_start(info)


def render_clip(
    video: Path,
    first_video_frame: int,
    windows: np.ndarray,
    out: Path,
    poster_at: int | None = None,
    size: tuple[int, int] = CLIP_SIZE,
) -> None:
    """Crop `len(windows)` frames from `video`, starting at `first_video_frame`, through the
    virtual camera, and encode them as H.264 (no audio, fast start). Writes a JPEG poster of
    frame `poster_at` (index into the clip) next to it."""
    import cv2

    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg_exe(), "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{size[0]}x{size[1]}",
        "-r", str(VIDEO_FPS), "-i", "-",
        "-an", "-c:v", "libx264", "-preset", "slow", "-crf", str(CLIP_CRF),
        "-pix_fmt", "yuv420p", "-g", str(VIDEO_FPS), "-movflags", "+faststart", str(out),
    ]  # fmt: skip
    cap = cv2.VideoCapture(str(video))
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(first_video_frame))
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)  # noqa: S603 - fixed local binary
    try:
        for k, win in enumerate(windows):
            ok, img = cap.read()
            if not ok:
                raise RuntimeError(f"{video.name}: no frame {first_video_frame + k}")
            frame = cv2.warpAffine(img, crop_matrix(win, size), size, flags=cv2.INTER_LINEAR)
            if poster_at == k:
                cv2.imwrite(str(out.with_suffix(".jpg")), frame, [cv2.IMWRITE_JPEG_QUALITY, 72])
            proc.stdin.write(frame.tobytes())
    finally:
        proc.stdin.close()
        proc.wait()
        cap.release()
    if proc.returncode:
        raise RuntimeError(f"ffmpeg failed for {out.name}")


# --------------------------------------------------------------------------- export
VIDEO_NOTE = (
    "Highlight clips: frames of the SoccerTrack v2 panorama, cropped by this project's virtual "
    "camera, scaled to 1280 x 720 and re-encoded (H.264, no audio)."
)


def export_video(
    game_dir: Path,
    calibration: Calibration,
    camera_samples: np.ndarray,
    halves: dict[int, dict],
    clips: list[dict],
    source: dict,
) -> dict:
    """Write `video.json`, `lut.bin` and `camera.bin` into an exported game folder."""
    lut, lut_spec = calibration.model.lut()
    lut.tofile(game_dir / "lut.bin")
    np.round(camera_samples).astype("<i2").tofile(game_dir / "camera.bin")
    payload = {
        "version": 1,
        "frame": {"width": FRAME_W, "height": FRAME_H, "fps": VIDEO_FPS},
        "halves": [{"period": p, **h} for p, h in sorted(halves.items())],
        "lut": {"file": "lut.bin", **lut_spec},
        "camera": {
            "file": "camera.bin",
            "fps": VIDEO_FPS / config.WEB_SAMPLE_STEP,
            "aspect": ASPECT,
        },
        "clips": clips,
        "calibration": {
            "method": "Fisheye intrinsics and a homography fitted on 65 pitch-line keypoints, "
            "plus a cubic correction fitted to player feet detected in the video (train / test "
            "split by frame). Sync offset per half: the frame shift with the most tracked players "
            f"within {HIT_PX} px of a detected player.",
            **calibration.report,
        },
        "source": {
            "name": source.get("name"),
            "url": source.get("url"),
            "license": source.get("license"),
            "license_url": source.get("license_url"),
            "note": VIDEO_NOTE,
        },
    }
    with (game_dir / "video.json").open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, indent=1, ensure_ascii=False)
    note = game_dir / "SOURCE.txt"
    if note.exists() and VIDEO_NOTE not in note.read_text(encoding="utf-8"):
        text = note.read_text(encoding="utf-8").rstrip("\n") + "\n" + VIDEO_NOTE + "\n"
        note.write_text(text, encoding="utf-8", newline="\n")
    return payload


def highlight_record(h: Highlight, file: str, size: tuple[int, int] = CLIP_SIZE) -> dict:
    d = asdict(h)
    d.update(
        {"file": file, "poster": file.replace(".mp4", ".jpg"), "width": size[0], "height": size[1]}
    )
    d["frames"] = h.end - h.start + 1
    return d
