"""Command line: `python -m match_analytics build` analyses the SoccerTrack v2 match(es) and
exports them for the web app; `video` adds the video layer; `serve` runs the dashboard locally."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from . import config, events, export, serve, soccertrack
from .analysis import MatchAnalysis, analyse
from .clip import Clip
from .insights import generate

ROOT = Path(__file__).resolve().parents[2]


def _export(clip: Clip, out: Path, label: str, short: str, t0: float) -> MatchAnalysis:
    print(f"[{clip.game_id}] analysing {clip.n_frames:,} frames")
    result = analyse(clip)
    path = export.export_game(result, out, label, short=short)
    names, goals = clip.team_names, {t: result.team[t]["goals"] for t in ("home", "away")}
    score = f"{names['home']} {goals['home']}-{goals['away']} {names['away']}"
    print(f"[{clip.game_id}] {score} -> {path} ({time.perf_counter() - t0:.1f}s)")
    return result


def load_soccertrack(match: str, root: Path) -> Clip:
    return soccertrack.load_match(match, root / match)


def cmd_build(args: argparse.Namespace) -> None:
    matches = soccertrack.find_matches(args.soccertrack_dir)
    if args.soccertrack is not None:
        matches = [str(m) for m in args.soccertrack]
    elif not matches:
        print(
            f"[soccertrack] no match folders in {args.soccertrack_dir}; keeping any exports "
            "already in the output folder (the raw files need a Hugging Face login, see README)"
        )
    for match in matches:
        t0 = time.perf_counter()
        print(f"[soccertrack-{match}] loading")
        clip = load_soccertrack(match, args.soccertrack_dir)
        full = f"{clip.full_name('home')} vs {clip.full_name('away')}"
        short = f"{clip.team_names['home']} v {clip.team_names['away']}"
        _export(clip, args.out, full, short, t0)

    games = export.write_index(args.out)
    print(f"index: {', '.join(g['id'] for g in games)}")


def cmd_insights(args: argparse.Namespace) -> None:
    clip = load_soccertrack(str(args.game).removeprefix("soccertrack-"), args.soccertrack_dir)
    for item in generate(analyse(clip)):
        print(f"- {item['title']}: {item['text']}")


def cmd_video(args: argparse.Namespace) -> None:
    """Calibrate the panorama against the tracking, then write video.json, the lookup table, the
    virtual-camera path and the highlight clips into the match's export folder."""
    import numpy as np

    from . import video

    match = str(args.match)
    folder = args.soccertrack_dir / match
    videos = video.video_files(match, folder)
    if not videos:
        raise SystemExit(f"no panorama videos in {folder} (see README, 'Video')")
    t0 = time.perf_counter()
    clip = load_soccertrack(match, args.soccertrack_dir)
    model = video.CameraModel.from_folder(match, folder)
    cache = folder / "derived"
    cache.mkdir(exist_ok=True)
    tracks, detections, starts = {}, {}, {}
    for p, path in videos.items():
        idx = np.flatnonzero(clip.period == p)
        starts[p] = int(idx[0])
        tracks[p] = clip.xy[idx]
        cached = cache / f"detections_{p}_{args.samples}.npz"
        if cached.exists():
            with np.load(cached, allow_pickle=False) as npz:
                detections[p] = {int(k): npz[k] for k in npz.files}
        else:
            print(f"[video] detecting players in {args.samples} frames of {path.name}")
            detections[p] = video.sample_detections(path, args.samples)
            np.savez_compressed(cached, **{str(k): v for k, v in detections[p].items()})
    cal = video.calibrate(model, tracks, detections)
    print(f"[video] offsets {cal.offsets}, held-out {cal.report['held_out']}")

    band = video.valid_band(video.background(next(iter(videos.values())), count=5))
    path25 = video.camera_path(model, clip.ball, clip.period, clip.fps, band)
    samples = path25[:: config.WEB_SAMPLE_STEP]
    step = config.WEB_SAMPLE_STEP
    halves = {}
    for p, path in videos.items():
        halves[p] = {
            "file": path.name,
            "frames": video.frame_count(path),
            "offset": cal.offsets[p],
            "start": starts[p],
            "time_start": video.stream_start(path),  # the browser's time of video frame 0
        }

    out_dir = args.out / clip.game_id
    clips = []
    if not args.no_clips:
        ev = events.with_attack_coords(clip)
        shots = events.shots_table(clip, ev)
        jersey = dict(zip(clip.players["player_id"], clip.players["jersey"]))
        shots["jersey"] = shots["from_player"].map(jersey)
        for h in video.select_highlights(shots, clip.period, clip.fps):
            if h.period not in videos:
                continue
            half = halves[h.period]
            first = max(h.start, half["start"] + half["offset"])
            last = min(h.end, half["start"] + half["offset"] + half["frames"] - 1)
            h.start, h.end = first, last
            windows = np.array([video.window_at(samples, g / step) for g in range(first, last + 1)])
            name = f"clips/{h.id}.mp4"
            print(f"[video] {name}: {h.kind} {h.team} {h.minute:.1f}'")
            video.render_clip(
                videos[h.period],
                first - half["start"] - half["offset"],
                windows,
                out_dir / name,
                poster_at=h.focus - first,
            )
            clips.append(video.highlight_record(h, name))
    elif (out_dir / "video.json").exists():  # keep the clips rendered earlier
        import json

        with (out_dir / "video.json").open(encoding="utf-8") as fh:
            clips = json.load(fh).get("clips", [])
    video.export_video(out_dir, cal, samples, halves, clips, clip.source)
    export.write_index(args.out)
    print(f"[video] wrote {out_dir / 'video.json'} ({time.perf_counter() - t0:.0f}s)")


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):  # Windows consoles default to cp1252
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="match-analytics", description=__doc__)
    parser.add_argument(
        "--soccertrack-dir",
        type=Path,
        default=ROOT / "data" / "soccertrack",
        help="folder with one sub-folder of SoccerTrack v2 files per match",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build", help="analyse and export the matches for the web app")
    build.add_argument(
        "--soccertrack",
        nargs="*",
        default=None,
        help="SoccerTrack match ids (default: every match found; the flag alone builds none)",
    )
    build.add_argument("--out", type=Path, default=ROOT / "web" / "data")
    build.set_defaults(func=cmd_build)

    ins = sub.add_parser("insights", help="print the generated findings for one match")
    ins.add_argument("--game", default="117093", help="SoccerTrack match id (117093)")
    ins.set_defaults(func=cmd_insights)

    vid = sub.add_parser("video", help="calibrate a SoccerTrack video and cut highlight clips")
    vid.add_argument("--match", default="117093", help="SoccerTrack match id")
    vid.add_argument("--out", type=Path, default=ROOT / "web" / "data")
    vid.add_argument("--samples", type=int, default=120, help="frames per half used to calibrate")
    vid.add_argument("--no-clips", action="store_true", help="skip rendering the clips")
    vid.set_defaults(func=cmd_video)

    srv = sub.add_parser("serve", help="serve the web app locally (with video seeking)")
    srv.add_argument("--port", type=int, default=8000)
    srv.add_argument("--bind", default="127.0.0.1")
    srv.add_argument("--dir", type=Path, default=ROOT / "web")
    srv.set_defaults(func=lambda a: serve.serve(a.dir, a.port, a.bind))

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
