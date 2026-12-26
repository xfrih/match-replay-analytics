# Match Replay Analytics

**Football tracking data turned into a video-synced match replay and an analyst's dashboard.**
The Python pipeline takes 25 Hz positions of all 22 players and the ball from a full university match,
**University of Tsukuba vs University of Tsukuba B** (SoccerTrack v2 dataset), and computes possession, attack
momentum, pressing (PPDA), team shape, passing networks and physical load. It also calibrates the real panoramic
match video against the tracking, so the dashboard plays the video with every player's ring and speed drawn on
it, above a 2D replay of all 90 minutes. The results go into a static web app (desktop and phone) and a written
analysis.

**Live demo:** https://xfrih.github.io/match-replay-analytics/ ·
**Analysis notebook:** [`soccertrack_analysis.ipynb`](notebooks/soccertrack_analysis.ipynb)

![Scoreboard, highlight clip synced with the 2D replay](docs/images/overview.png)

## What the data says

University of Tsukuba 2–3 University of Tsukuba B, 25 November 2023. Every number below is reproduced by the
pipeline and the executed notebook.

- **A new source is a data-quality problem first.** The raw positions are rounded to about 1 m, so a naive pipeline
  (difference the positions, drop glitches above 12 m/s) reports **0.0 km for every player**: each real movement
  arrives as a single 26 m/s jump and gets filtered out. The pipeline uses the provider's speed channel instead
  (262.5 km in total), which agrees frame by frame with speed from smoothed positions (r = 0.97).
  The first-half ball-action labels also run **one second late**: shifting them 25 frames brings the labelled
  player from a median 4.9 m to 1.05 m from the ball. The importer detects both issues from the data.
- **Inferred pass outcomes hold up against an independent channel.** The labels say *pass* but not whether it
  arrived. I call a pass complete when a team-mate makes the next labelled action. The provider's frame-by-frame
  possession status, not used by that rule, agrees for **96% of complete passes** and **73% of interceptions**
  (3% contradict it, the rest are contested balls).
- **Video and tracking agree once the lens is modelled, and the video finds its own sync.** Applied straight to
  the video frames, the provider's homography misses the 65 pitch keypoints by a median 568 px: it maps to the
  *undistorted* image. Adding the fisheye lens model brings the keypoint error to 0.85 px. Against players detected
  in the video (background subtraction, one-to-one matching), 25% of tracked players then land within 10 px of a
  detection; a correction fitted to those detections raises that to **57–59% on held-out frames** (median 5.6–6.2 px
  for matched players), and a correction fitted on one half scores 56–59% on the other. The same score, scanned over
  frame shifts, puts the first-half video **25 frames (1 s) behind the tracking** and the second half in sync: the
  same offset the ball-action labels showed, found independently. The likely cause is in the file itself: the
  first-half video stream starts at 1.0 s in its container (the second half at 0), so anything that counts decoded
  frames from zero runs exactly 25 frames behind the match clock. The browser plays by container time, so the
  dashboard stores that start per half.
- **The comeback came from control and pressing height, not running.** Tsukuba led 2–0 at half-time. Tsukuba B
  then made 10 changes (Tsukuba 4), and its share of the ball rose from 37% to 54%, pass accuracy from 76% to 84%,
  and final-third entries from 9 to 22. Its PPDA fell from 13.1 to 10.4 and it won the ball 8 m further up the
  pitch, while its running per minute barely moved (1,471 → 1,440 m). Caveat: a team leading 2–0 may sit deeper by
  choice, and one match cannot separate that from the substitutions.

The notebook works through each finding with its checks and caveats.

## Features

| | |
|---|---|
| **Match video** | Highlight clips of every goal and the best chances, cut by a ball-following virtual camera from the 4K panorama. The video is the clock, and the 2D replay beside it (below it on a phone) follows the frame on screen. An overlay draws team rings at the players' feet, their speed in km/h and a yellow ring on the player with the ball. *Full match* opens the 90-minute panorama from your own disk (never uploaded) and pans the same virtual camera over it |
| **Replay** | 2D canvas replay of the whole match at any speed (1–16×), scrubber with goal and shot markers, comet trails, team-shape hulls, defensive lines, live speed labels, pass and shot arrows from the event log, click-to-follow a player, running score, possession and distance |
| **Match overview** | Attack momentum per minute (home up, away down) with goal and substitution icons; rings for attacks, dangerous attacks and possession; shots and corners; two-sided bars for passing, pressing and running; a vertical key-event timeline with the running score, half-time and full time. Click any bar or event to watch it. Substitutions made at the same minute are grouped into one row |
| **Key findings** | Plain-language insights *generated from the data* by the pipeline, so they stay true when a metric changes |
| **Match flow** | Possession, distance, high-speed running, compactness, defensive-line height and passes in 5-minute windows (one button per metric), with crosshair tooltips and a table view |
| **Team shape** | Average positions in and out of possession, convex hulls, and a metrics table |
| **Passing network** | Each team's most-used lineup, with nodes at average in-possession positions |
| **Shot map and players** | Shots with outcome and distance, plus a per-team summary and a shot list in match order; click a shot to watch it. Sortable player table, per-player heatmap and distance by speed zone |
| **App shell** | One view per tab (Replay, Overview, Findings, Match flow, Team shape, Passing, Shots, Players, Method) with shareable URLs. A search box (`Ctrl K` or `/`) jumps to any player, goal, substitution, highlight or view. *Share moment* copies a link that opens the replay at the current second. Keyboard shortcuts (`?`) and a phone layout. A "matchday report" look: the replay sits on a dark stage, the analysis on warm paper with serif headlines |
| **Honest gaps** | What the dataset does not record (cards, shots on target, duels) is shown as not labelled, never as zero, and inferred values (pass outcomes, corners) are labelled as inferred in the Method section |

![Match overview: the result, the scorers and attack momentum minute by minute](docs/images/match-overview.png)

<table>
  <tr><th>Video overlay, computed from the tracking in the browser</th><th>On a phone</th></tr>
  <tr>
    <td><img src="docs/images/replay.png" alt="Highlight clip with team rings, speeds and the ball carrier" width="560"></td>
    <td><img src="docs/images/mobile.png" alt="The dashboard on a phone" width="240"></td>
  </tr>
</table>

| Match flow | Passing network |
|---|---|
| ![Match flow](docs/images/match-flow.png) | ![Passing network](docs/images/passing-network.png) |

## How it works

```mermaid
flowchart LR
  S[SoccerTrack v2 XML + JSON<br/>tracking + ball actions] --> T[soccertrack.py<br/>importer]
  P[Panorama video<br/>+ calibration] --> V[video.py<br/>lens model · sync · virtual camera]
  T --> C[Clip<br/>one data contract]
  C --> D[kinematics · possession<br/>shape · events · overview]
  D --> E[analysis.py<br/>MatchAnalysis]
  E --> F[insights.py<br/>generated findings]
  E --> G[export.py<br/>JSON + binary]
  F --> G
  G --> H[web/ static dashboard<br/>Canvas + SVG]
  T --> V
  V --> K[highlight clips · lookup table<br/>camera path · sync offsets]
  K --> H
  E --> N[notebook<br/>deeper analysis]
```

- **One data contract.** The importer produces a `Clip`: positions in metres from the centre spot, NaN when a
  player is off the pitch, and an event table. The metrics, the replay and the dashboard only see the `Clip`, never
  the provider's file format, so another tracking source (or a future video-based extractor) plugs in with a new
  importer and no change downstream.
- **Every threshold lives in one place** ([`config.py`](src/match_analytics/config.py)), and every metric has a unit
  test on a synthetic match whose answers can be worked out by hand.
- **The web app has no build step and no dependencies.** It uses ES modules, Canvas for the replay and SVG for the
  charts. The whole match is about 6 MB of data: positions are stored as int16 decimetres at 5 Hz, and the browser
  interpolates between samples.
- **The video overlay is computed in the browser, not burnt in.** The pipeline exports a 68 KB lookup table from
  pitch metres to panorama pixels and the virtual camera's path at 5 Hz. The browser projects each player through
  both, so the same overlay works on the published clips and on the full-match video a visitor opens locally.

## Methodology

| Metric | Definition |
|---|---|
| Speed | The provider's speed channel. Raw positions are rounded to about 1 m, so frame differences are unusable; positions smoothed over 0.5 s drive only the replay and team shape. (For a source without a speed channel, the pipeline differentiates positions, drops samples above 12 m/s and smooths over 0.5 s) |
| Top speed | Fastest speed held for at least 0.5 s (a plain max picks up single-frame spikes) |
| Sprint / HSR | Sprint = at least 1 s above 25.2 km/h. High-speed running = distance above 19.8 km/h |
| Possession | The provider's frame-by-frame ball status (home, away, contested or dead). Contested and dead-ball frames count for nobody |
| Passes | Labels have no outcome or receiver. A pass is complete when the next labelled action is by a team-mate, who becomes the receiver; otherwise it went out, was blocked or was intercepted |
| Event timing | The label clock offset is estimated per half from the labelled player's distance to the ball (+1 s in the first half) |
| PPDA | Opponent pass attempts in their own 60% ÷ defensive actions there: tackles, blocks and inferred interceptions (duels and fouls are not labelled). Compare it between the teams and halves of this match, not with PPDA from other providers |
| Team shape | 10 outfield players at 5 Hz: width, depth, convex-hull area, and defensive line = mean depth of the 4 deepest players |
| Pass network | Longest stretch without a substitution. Node = mean position while in possession. Link = 3 or more passes |
| Attack momentum | Per minute, seconds of possession with the ball in the attacking third; a second in the opponent's box counts twice. Bars show home minus away. Ball-tracking gaps up to 3 s keep the last position |
| Attacks | A possession spell in which the ball reaches the attacking third. *Dangerous*: it reaches the opponent's box or ends in a shot |
| Corners | Not labelled. Inferred when a pass directly follows an out-of-play label and starts within 4 m of a corner flag in the passing team's attacking half. Checked on Metrica Sports' open sample games, where corners are labelled: the rule finds 12 of 18 with no false positives, so the count is a lower bound |
| Substitutions | From the tracking: a stint that starts after a half has begun is an "on", one that ends early an "off"; an on and an off of the same team within 60 s are one change |
| Video sync | Fisheye intrinsics plus a homography refitted on the 65 pitch keypoints, then a cubic correction fitted to player feet detected in the video. The sync offset per half is the frame shift with the most tracked players within 10 px of a detection |
| Not recorded | Shots on target, body part, duels and cards: shown as not labelled, never as zero |

## Tech stack

Python 3.11 · pandas · NumPy · OpenCV · SciPy · ffmpeg · matplotlib · Jupyter · pytest · ruff · vanilla
JavaScript (ES modules) · Canvas · SVG · GitHub Actions · GitHub Pages

## Quickstart

The processed match (tracking, events, stats and the highlight clips) is committed in
`web/data/soccertrack-117093/`, so the dashboard runs without downloading anything:

```bash
git clone <this repo> && cd match-replay-analytics
python -m venv .venv
.venv/Scripts/activate          # Windows;  macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"

python -m match_analytics serve        # open http://localhost:8000
pytest                                 # unit tests, plus a check that the committed export is current
```

`serve` is a static server that answers HTTP Range requests. `python -m http.server -d web` also works, but it
always sends whole files, so the browser cannot seek inside the highlight clips (GitHub Pages can).

### Rebuilding from the raw data

The raw files are gated on Hugging Face:

1. Sign in to Hugging Face and accept the terms of [atomscott/soccertrack-v2](https://huggingface.co/datasets/atomscott/soccertrack-v2).
2. Download three files into `data/soccertrack/117093/` (the folder name is the match id):
   - `raw/117093/117093_tracker_box_data.xml` (tracking, 216 MB)
   - `raw/117093/117093_tracker_box_metadata.xml` (teams and players)
   - `bas/117093/117093_12_class_events.json` (ball-action labels)
3. Run the pipeline. `build` picks up every match folder it finds:

```bash
python -m match_analytics build                        # analyse and export (~20 s)
python -m match_analytics insights                     # print the generated findings
python notebooks/build_soccertrack_notebook.py         # data-quality checks and the comeback analysis
```

To rebuild the video layer (sync, overlay and highlight clips), also download
`videos/117093/117093_panorama_1st_half.mp4` and `..._2nd_half.mp4` (3.3–3.5 GB each) with
`117093_keypoints.json` and `117093_camera_intrinsics.npz` into the same folder, then:

```bash
pip install -e ".[video]"                  # OpenCV, SciPy, an ffmpeg binary
python -m match_analytics video            # calibrate, measure the sync, cut the clips (a few minutes)
python -m match_analytics video --no-clips # recalibrate only, keep the clips
```

On the dashboard, *Full match → open your video file* plays those two files from your disk with the overlay.

## Project structure

```
src/match_analytics/
  config.py       every threshold and constant
  clip.py         the Clip data contract
  soccertrack.py  SoccerTrack v2 importer (stream the XML, align labels, infer pass outcomes)
  kinematics.py   speed, distance, speed zones, sprints, sustained top speed
  possession.py   frame-by-frame possession, possession spells
  shape.py        width, depth, hull area, defensive line, average positions
  events.py       passing, shots, PPDA, lineup windows, pass networks
  analysis.py     runs everything -> MatchAnalysis; 5-minute timeline
  overview.py     attack momentum, attacks, corners and cards, substitutions, key-event timeline
  video.py        lens model, video sync, virtual camera, highlight clips
  insights.py     data-generated findings
  export.py       JSON + binary files for the web app
  serve.py        local static server with HTTP Range support (video seeking)
  cli.py          `python -m match_analytics build | insights | video | serve`
tests/            unit tests on synthetic matches, plus checks on the committed export
notebooks/        build_soccertrack_notebook.py (source) -> soccertrack_analysis.ipynb (executed)
web/              static dashboard: index.html, assets/js/ (main, data, replay, video, overview,
                  views, charts, pitch, icons, util), assets/fonts/ (Geist, Newsreader, OFL); data/ holds the
                  committed match export
```

## Deploying

Push to GitHub, then go to **Settings → Pages → Source: GitHub Actions**. The `pages.yml` workflow runs the tests
and publishes `web/` with the committed match export (CI cannot fetch the gated raw files). A test fails if that
export no longer matches the exporter's format, thresholds or method texts, so it cannot go stale silently.
`ci.yml` lints and tests every push.

## Limitations and roadmap

One match between two squads of the same university, so the findings describe this match and do not generalise.
Pass outcomes, receivers and interceptions are inferred from the order of the labels, and shots on target, duels
and cards are not labelled. Tracking noise affects peak speeds, and distances and speeds come from the provider's
tracking system, so compare them within this match rather than with other providers' figures.

Next steps:
- [ ] Expected-goals (xG) model trained on StatsBomb open data, to measure chance quality rather than shot count
- [ ] Pitch control (space ownership) per frame
- [x] Video sync: lens model, per-half sync offset and a virtual camera over the panorama
- [ ] Tracking from video: run a pretrained detector and ByteTrack on the panorama, map players to the pitch with the
      calibration above, and score the result against the dataset's ground-truth tracking. The output is a `Clip`,
      so the dashboard works on it unchanged

## Credits

Data: [SoccerTrack v2](https://huggingface.co/datasets/atomscott/soccertrack-v2) under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The files in `web/data/soccertrack-117093/` are derived
from it (converted to metres, smoothed, resampled to 5 Hz, events converted, metrics computed; the highlight clips
are cropped from the panorama, scaled to 1280 × 720 and re-encoded without audio; see the `SOURCE.txt` there). The
full match video is never redistributed. Please cite: Scott, A., Uchida, I., Kuroda, K., Kim, Y. and Fujii, K.
(2025). *SoccerTrack v2: A Full-Pitch Panoramic Video Dataset for Game State Reconstruction and Ball Action
Spotting.* arXiv:2508.01802.

The replay idea was inspired by
[pitch-replay](https://github.com/Sujar-Henry/pitch-replay). This project is an independent implementation focused
on analysis. Code: MIT license (see [LICENSE](LICENSE)). Fonts: [Geist and Geist Mono](https://github.com/vercel/geist-font)
(SIL Open Font License 1.1, see `web/assets/fonts/OFL.txt`) and [Newsreader](https://github.com/productiontype/Newsreader)
(SIL Open Font License 1.1, see `web/assets/fonts/OFL-Newsreader.txt`), self-hosted.
