# SVCS developer guide

Start here if you are new to the code, or coming back after a while. It covers
what lives in this repo, how to set up, run, test and package each part, and
the conventions the project follows. Depth lives in the documents it links to;
this file stays short so it can stay correct.

Last full rewrite: 2026-09-24 (the previous guide is kept at
[docs/archive/DEV-SPRING-2026.md](docs/archive/DEV-SPRING-2026.md)).
Last updated: 2026-12-15, for the v3.4.0 release.

New to the project? Read the [README](README.md) or open the interactive
overview at [docs/overview/index.html](docs/overview/index.html) (also hosted
at <https://claude.ai/artifact/Suq2KMZAohkr7gSqQpB3jk>) before this guide.

Contents: [What's new](#whats-new-december-2026) |
[The three products](#the-three-products) | [Repo layout](#repo-layout) |
[Desktop](#desktop-app-python) | [Android](#android-app-kotlin) |
[Releases](#releases) | [Conventions](#conventions) | [Where next](#where-to-read-next)

## What's new (December 2026)

The capstone course ended with the final showcase on 2026-12-09. Development
continues after it on the same repo.

- **v5.1.0**: label videos by hand on top of Deep search, quicker search and
  motion detection. Release assets are `SVCS-Setup-5.1.0.exe`,
  `svcs-mobile-v5.1.0.apk` (and `-universal`), `SVCS-5.1.0-macOS-arm64.zip`
  and `SHA256SUMS.txt`. See `docs/releases/release-notes-v5.1.0.md`.
- **v5.0.0**: desktop layout, live numbers and video analysis on the Metrics
  tab, the Dev tab, weak search matches hidden, faster scans without a graphics
  card and a Brazilian plate reader choice. Release assets are
  `SVCS-Setup-5.0.0.exe`, `svcs-mobile-v5.0.0.apk` (and `-universal`),
  `SVCS-5.0.0-macOS-arm64.zip` and `SHA256SUMS.txt`. See
  `docs/releases/release-notes-v5.0.0.md`.
- **v4.2.0** (Dec 27): SVCS in its own window on Windows, stopped cars kept in
  modes 2 and 3, shaky camera handling, automatic indexing and the redesigned
  Advanced view. Release assets are `SVCS-Setup-4.2.0.exe`,
  `svcs-mobile-v4.2.0.apk` (and `-universal`), `SVCS-4.2.0-macOS-arm64.zip` and
  `SHA256SUMS.txt`. See `docs/releases/release-notes-v4.2.0.md`.
- **v4.1.0** (Dec 23): Deep search, search by picture, known vehicles, the
  plate reader in the Windows build, a security and correctness pass and the
  move to one `surveillance` package. Release assets are
  `SVCS-Setup-4.1.0.exe`, `svcs-mobile-v4.1.0.apk` (and `-universal`),
  `SVCS-4.1.0-macOS-arm64.zip` and `SHA256SUMS.txt`. See
  `docs/releases/release-notes-v4.1.0.md`.
- **v3.4.0 released** (Dec 9, tag `v3.4.0`): the desktop and Android apps now
  share one version number. Release assets are `SVCS-Setup-3.4.0.exe`
  (unsigned), `svcs-mobile-v3.4.0-showcase.apk` (package
  `org.svcs.mobile.debug`, installs next to an older build) and
  `SHA256SUMS.txt`. 2,761 desktop tests and 172 Android unit tests passed.
- **Phone to desktop handoff**: QR pairing (`svcs://pair` link carrying the
  server address, a one time device token and the HTTPS certificate
  fingerprint, which the phone pins), Send to desktop with chunked,
  resumable uploads through WorkManager, an arrival pop-up and phone name
  labels in the Library.
- **Demo mode** keeps full brightness by default; the background dim is opt in.
- **v3.0.0-dev to v3.3.0-dev** (Nov 24 to Nov 29) were pre-release builds on
  the way to 3.4; see their GitHub release pages.
- **New README and overview page** (Dec 15): the README was rewritten for
  3.4, and `docs/overview/index.html` is a self contained page with a live
  mode demo, results, install steps and team credits.

### Earlier (September 2026)

The desktop app, the graded capstone deliverable, was done and delivered. Then
the Android app turned from a remote control into a real compressor:

- **Standalone compressor** (Sep 22). The phone compresses video itself with
  its hardware encoder through Jetpack Media3 Transformer, in a WorkManager
  job promoted to a `mediaProcessing` foreground service, and writes to
  `Movies/SVCS` through MediaStore. Quality presets or size limits (Discord,
  Discord Nitro, WhatsApp, Instagram, X, email, or a typed size), H.265 or
  H.264, remove audio, share in from any app. No server, no network.
- **SAVED tab** (Sep 22): searchable, filterable history of on-device jobs with
  thumbnails.
- **Smart Compress, beta** (Sep 22-23): YOLOv8n exported to INT8 TFLite (3.3
  MB) runs on the phone through LiteRT over a sample of frames. If no person,
  vehicle, animal or carried item shows up anywhere, the bitrate is cut 35%;
  it never raises it. True per-region encoding is the next step.
- **UI redesign, 1.1.0-beta** (Sep 23): the SVCS design system (Bebas Neue,
  Space Mono and Outfit fonts, a full Material 3 color mapping, custom
  components and line icons), one layout per job state, honest size estimates.
- **Released** as GitHub Release `v1-beta` (arm64 and universal APKs plus
  checksums). F-Droid/IzzyOnDroid metadata is ready under
  `mobile/android/fastlane/`.
- **Cleanup sweep** (Sep 24): see
  [docs/project-records/CLEANUP-2026-09.md](docs/project-records/CLEANUP-2026-09.md). Highlights: CI runs
  again (it had been pointing at a deleted branch) and now covers Android
  too, `requirements.txt` is generated from `uv.lock`, the Windows download
  links and one-line installer work again, the Android `ui/` package is
  organized by feature, and the flaky Android settings test is fixed.

- **1.2.0-beta released** (Sep 24, tag `v1.2-beta`):
  Smart Compress region-of-interest encoding on phones whose encoder
  supports Android 15's FEATURE_Roi (built and unit-tested, not yet seen on
  such a phone), per-phone calibration so size-limit jobs land closer to
  the limit without going over, a notice when the encoder quietly lowers
  the resolution or switches codec, and one SERVER tab for Server Mode.
  Notes: [docs/releases/release-notes-mobile-1.2.0-beta.md](docs/releases/release-notes-mobile-1.2.0-beta.md).

- **1.2.1-beta prepared** (Sep 24, not released yet): a hotfix for a
  compression bug found right after 1.2.0-beta shipped. Flat quality and
  size-limit presets could ask an encoder for more bitrate than the source
  video actually had, so a small clip could come out larger than it went
  in; both the Android compressor and the desktop pipeline now cap the
  requested bitrate to the source's own rate. See
  [docs/releases/release-notes-mobile-1.2.1-beta.md](docs/releases/release-notes-mobile-1.2.1-beta.md).

The Android plan and progress notes live in
[mobile/android/STANDALONE-COMPRESSOR-ROADMAP.md](mobile/android/STANDALONE-COMPRESSOR-ROADMAP.md);
open UI work is ranked in [mobile/android/UI-REVIEW.md](mobile/android/UI-REVIEW.md).

## The products

| Product | Tech | Where | Status |
|---|---|---|---|
| Desktop app: web dashboard + selective compression pipeline for camera footage | Python 3.11, Flask (28 route modules), OpenCV (contrib), ONNX Runtime (YOLOv8n), FFmpeg | `src/`, `run_gui.py`, `installer/` | 3.4.0 released (tag `v3.4.0`, Windows installer) |
| Android standalone compressor | Kotlin, Jetpack Compose, Media3 Transformer, WorkManager, LiteRT | `mobile/android/` | 3.4.0 (versionCode 20) released as a showcase APK |
| Android Server Mode and phone handoff: QR pairing, Send to desktop, library, live view, events, metrics | Kotlin, OkHttp, ExoPlayer (HLS), CameraX + ZXing | `mobile/android/` (`net/`, `ui/server/`) | Same APK, optional |
| SVCS Web: optional multi-user cloud companion | React, Vite, Supabase | `web/` (own CI in `.github/workflows/web.yml`) | In review; never runs compression |

The desktop pipeline in one paragraph: background subtraction (MOG2, KNN or
GMG) finds moving regions, the YOLOv8n detector confirms which ones are people,
vehicles or animals, and FFmpeg encodes those regions at high quality while the
static background is compressed hard or dropped, depending on the recording
mode (0 to 3). Details: [docs/architecture/SYSTEM-ARCHITECTURE.md](docs/architecture/SYSTEM-ARCHITECTURE.md).

## Repo layout

```
run_gui.py            desktop entry point (Dockerfile, AppImage and the frozen exe use it)
src/surveillance/     the installed Python package (one import path: surveillance.x)
  engine/             video processing, no Flask: pipeline/ (loop, modes, presets),
                      motion/, detection/, compression/, enhancement/
  media/              ffmpeg resolution, frame and multi source, RTSP, ONVIF, watch folder
  storage/            db, compressed index, paths, integrity, upload limits
  crypto/, events/, telemetry/
  server/             Flask app: app.py, routes/ (one blueprint per area),
                      services/, security/, web/ (templates and static/js)
  demo/               demo rendering
tests/                desktop tests, in folders that mirror src/surveillance (engine, media, storage,
                      crypto, events, telemetry, server, demo), plus security/ (security guards),
                      js/ (Node suites) and repo/ (release, docs and repo hygiene checks)
installer/            PyInstaller spec, Inno Setup script, build.ps1, AppImage, winget, one-line installer
mobile/android/       Android app (Gradle project) and its docs
docs/                 documentation; docs/README.md is the map
  overview/index.html the interactive project overview (no build step)
web/                  SVCS Web, the optional React + Supabase companion
scripts/              helper scripts; scripts/README.md lists them
data/, models/        local test data and model weights (mostly gitignored)
pyproject.toml, uv.lock   the Python dependency source of truth
```

Everything imports as `surveillance.<area>.<module>`. `uv sync` installs the
package in editable mode; to run a module directly, use
`uv run python -m surveillance.server.app`.

## Desktop app (Python)

### Set up

1. Install [uv](https://docs.astral.sh/uv/) (it also provides Python 3.11) and
   FFmpeg on your PATH (`sudo apt install ffmpeg`, `brew install ffmpeg`,
   `winget install Gyan.FFmpeg`). Windows, Linux and macOS all work; the
   Windows installer and PowerShell scripts are first-class.
2. `uv sync --frozen` installs the core app from `uv.lock` into `.venv`.
   Optional extras: `--extra enhance` (Real-ESRGAN super-resolution),
   `--extra torch` (PyTorch detector and ONNX export parity),
   `--extra onnx-export`, `--extra crash-reporting`. Do not use
   `--extra plates` in your main environment: it replaces
   `opencv-contrib-python` and breaks background subtraction. Install the
   plate reader with `scripts/dev/install_plates.ps1` instead.
3. Check the machine: `bash scripts/dev/check_deps.sh` (Linux/macOS) or
   `.\scripts\dev\setup_new_pc.ps1` (Windows, also installs what is missing).

OpenCV must be the contrib build (`cv2.bgsegm` provides GMG).
`requirements.txt` is generated from the lock for pip-only users
(`python scripts/release/export_requirements.py`); never edit it by hand, and add
dependencies in `pyproject.toml` followed by `uv lock`.

### Run

```bash
uv run python run_gui.py                 # dashboard on http://localhost:5000
uv run python run_gui.py --host 127.0.0.1 --no-browser
uv run python -m surveillance.engine.pipeline.pipeline --help   # the pipeline without the GUI
```

Binding to anything other than localhost requires a dashboard login
(`--username/--password` or `SVCS_DASHBOARD_USER`/`SVCS_DASHBOARD_PASSWORD`).
Since 2026-12-15 a network bind keeps plain HTTP (port 5000) on 127.0.0.1 and
serves the network over HTTPS only (port 5443, self-signed, the certificate
the phone pins), so the Basic Auth password never crosses the network in
cleartext. `--http-on-network` or `SVCS_HTTP_ON_NETWORK=1` restores plain HTTP
on `--host`; the Docker image uses it because its port mapping targets 5000.
To reach a server from outside your network, use a VPN such as WireGuard or
Tailscale. Do not port-forward and do not use a public tunnel such as ngrok:
the dashboard serves footage of real people. Plain HTTP on port 5000 stays on this
computer; other devices use HTTPS on port 5443 (self-signed), and
`--http-on-network` (or `SVCS_HTTP_ON_NETWORK=1`) opts back in, as the Docker image does.

Test footage is not in the repo; [docs/testing/TEST-DATA.md](docs/testing/TEST-DATA.md)
explains how to build the CDnet 2014 and VIRAT sets locally.

### Enhancement module (super-resolution) setup

The SR Model dropdown offers 6 real backends plus bicubic, all in
`src/surveillance/engine/enhancement/enhancer.py`: ESPCN, FSRCNN, EDSR and LapSRN run through
OpenCV's `cv2.dnn_superres`; Real-ESRGAN and RealESRNet run through basicsr's
RRDBNet (`--extra enhance`). Every one of them needs its weights file
downloaded into `models/` first, or it silently (and honestly - see the SR
ENHANCE chip and the pipeline log) falls back to bicubic.

Fetch every model in one step:

```bash
uv run python scripts/release/download_enhance_models.py          # all 6
uv run python scripts/release/download_enhance_models.py espcn edsr   # just these
```

Two models are only published as PyTorch weights, so they are converted to
ONNX on your machine. This also checks a pinned SHA-256 first. It writes
`models/realesr-general-x4v3.onnx` (the "Real-ESRGAN General" choice) and
`yolov8n-pose.onnx` (the pose check). The installer bundles both if they exist.

```bash
uv sync --extra torch --extra onnx-export
uv run python scripts/release/export_onnx_models.py
```

Or by hand, into `models/`:

| Model | File(s) | Source | License |
|---|---|---|---|
| ESPCN | `ESPCN_x2.pb`, `x3`, `x4` (~90 KB each) | [fannymonori/TF-ESPCN](https://github.com/fannymonori/TF-ESPCN) | Apache-2.0 |
| FSRCNN | `FSRCNN_x2.pb`, `x3`, `x4` (~40 KB each) | [Saafke/FSRCNN_Tensorflow](https://github.com/Saafke/FSRCNN_Tensorflow) | Apache-2.0 |
| EDSR | `EDSR_x2.pb`, `x3`, `x4` (~38 MB each) | [Saafke/EDSR_Tensorflow](https://github.com/Saafke/EDSR_Tensorflow) | Apache-2.0 |
| LapSRN | `LapSRN_x2.pb`, `x4`, `x8` (1.3-4 MB) | [fannymonori/TF-LapSRN](https://github.com/fannymonori/TF-LapSRN) | Apache-2.0 |
| Real-ESRGAN | `RealESRGAN_x4plus.pth` (~64 MB) | [xinntao/Real-ESRGAN releases](https://github.com/xinntao/Real-ESRGAN/releases) | BSD-3-Clause |
| RealESRNet | `RealESRNet_x4plus.pth` (~64 MB) | [xinntao/Real-ESRGAN releases](https://github.com/xinntao/Real-ESRGAN/releases) | BSD-3-Clause |

All redistributed under their original permissive licenses with attribution
kept in this table; `scripts/release/download_enhance_models.py` fetches directly
from these same upstream URLs, it does not re-host anything.

The script pins each source to a commit or release tag and refuses any file
whose SHA-256 differs from the one it lists (the `.pth` files are pickles,
so a swapped file would run code). To move to a newer upstream file, change
the pinned commit, download it once, and replace its hash in `_FILES`. A
file fetched by hand should be checked against that same hash.

Two real bugs found and fixed 2026-09-24 while wiring this up, worth knowing
about if SR ever silently stops working again:

- **`cv2.dnn_superres` has no implementation** if plain `opencv-python` or
  `opencv-python-headless` is ever installed alongside
  `opencv-contrib-python` in the same environment - whichever installed
  *last* wins and silently overwrites the contrib build's compiled module,
  with no error, no warning, just an empty `cv2.dnn_superres` namespace
  (`bgsegm`/GMG background subtraction breaks the same way). This is exactly
  what `--extra plates` does (see "Set up" above) - if SR or GMG stop
  working, check `pip show opencv-python opencv-python-headless
  opencv-contrib-python` for more than one installed, and fix with
  `pip uninstall opencv-python opencv-python-headless && pip install
  --force-reinstall opencv-contrib-python`.
- **basicsr breaks on torchvision >= 0.17** (`ModuleNotFoundError:
  torchvision.transforms.functional_tensor`), which made Real-ESRGAN/
  RealESRNet silently and permanently fall back to bicubic no matter how
  correctly they were configured - the existing `except ImportError` catch
  swallowed it cleanly, so it never crashed, it just never worked.
  `enhancer._ensure_torchvision_functional_tensor_shim()` patches around
  this automatically; no action needed, but if you see that traceback
  outside `enhancer.py` (e.g. importing basicsr directly in a script), apply
  the same shim there.

### Test and lint

```bash
uv run pytest                            # full suite (~2,770 tests, 4 to 6 minutes)
uv run pytest tests/security             # auth, CSRF, SQLi, XSS, SSRF, traversal, crypto
uv run pytest tests/engine/test_encoder_r4.py -q   # one file
uvx ruff check .                         # pyflakes rules, kept clean (config in pyproject)
python scripts/dev/check_doc_links.py        # after moving or renaming docs
```

Skips are expected for things this machine lacks: CDnet clips, a webcam, an
NVIDIA GPU for NVENC, libvmaf. CI (`.github/workflows/ci.yml`) runs the suite
on Linux and Windows, plus the Android unit tests and a debug build, for every
push to `main` and `mobile` and every PR to `main`. `web.yml` covers `web/`,
`appimage.yml` builds the AppImage by hand, and `macos.yml` is a manual
macOS build. More: [docs/testing/TESTING.md](docs/testing/TESTING.md).

Some tests pin things you might want to move, so check before renaming:
`tests/server/test_gui_state_reexports.py` pins the private names re-exported from
`surveillance.server.app`, the route-registration tests list every Flask route, and the
release tests read `docs/RELEASE-CHECKLIST.md`, `docs/BLOCKERS.md` and
`docs/releases/release-notes-v2.2.0-beta.md`, and `tests/repo/test_download_page.py`
checks that the README keeps a `## Download` section with a release tag link. `installer/svcs.spec` has
PyInstaller hidden imports for modules loaded dynamically.

### Package

- **Windows installer:** `installer\build.ps1 -Installer` (PyInstaller, then
  Inno Setup), with `-Edition server|field` and `-Sign`. See
  [docs/build/BUILD-AND-RELEASE.md](docs/build/BUILD-AND-RELEASE.md).
- **Linux AppImage:** `installer/build.sh`, also built by the manual
  `AppImage` workflow.
- **Docker:** `docker compose up --build` (set `SVCS_DASHBOARD_PASSWORD`).
- **Version** lives in three places that must match: `pyproject.toml`,
  `installer/svcs.iss` and `src/surveillance/telemetry/version.py`.

### Search by picture (local model)

Code: `engine/search/` (model files, tokenizer, frame and object crops), `storage/db/vectors.py`, `server/services/visual_search.py`, `server/routes/visual_search_bp.py`.

- The model is SigLIP 2 base 224: a 4-bit vision file, an int8 text file and the tokenizer. Get it with the button on the Search tab, or `uv run python -m surveillance.engine.search.model_files`. `SVCS_SEARCH_MODEL_DIR` overrides the folder. The field edition refuses the download, so copy the files in.
- Vectors live in `metadata.db`. Hidden and encrypted clips lose theirs at the next index run. If you change the model or which pictures are taken, change `MODEL_ID` so clips are indexed again.
- Installs that used the earlier CLIP model can delete `models/clip-vit-base-patch32` from the data folder.
- Measured on 68 clips from fixed cameras with 38 phrases (right clip first): CLIP ViT-B/32 16, CLIP ViT-B/16 21, SigLIP 2 base 34. The int8 SigLIP 2 vision file scores 20, so keep the 4-bit one.
- Every kind of crop helped. Leaving out tiles, moving regions, full frames or objects each lost accuracy. Saving object type or colour as an extra ranking signal did not help.
- Embed one picture per run: a quantized model can give a different vector depending on its batch.

## Android app (Kotlin)

Full module guide: [mobile/android/README.md](mobile/android/README.md).

### Set up

- JDK 17 and the Android SDK with platform 35 and build-tools 35 (Android
  Studio installs both; AGP fetches build-tools 34 itself). Without Android
  Studio: install the command-line tools, then
  `sdkmanager "platform-tools" "platforms;android-35" "build-tools;35.0.0"`.
- Point Gradle at the SDK with `ANDROID_HOME` or an untracked
  `mobile/android/local.properties` containing `sdk.dir=/path/to/sdk`
  (`pwsh -File mobile/android/verify-toolchain.ps1 -WriteLocalProperties`
  writes it on Windows).
- Pinned versions: Kotlin 2.1.0, AGP 8.7.3, Gradle 8.11.1, Compose BOM
  2024.12.01, Media3 1.5.1, LiteRT 1.4.2 (2.x needs Kotlin 2.3), minSdk 29,
  targetSdk 35.

### Build and test

```bash
cd mobile/android
./gradlew testDebugUnitTest              # 172 JVM tests at 3.4.0, all green
./gradlew assembleDebug                  # package org.svcs.mobile.debug
./gradlew assembleRelease                # R8, ABI splits + universal APK
./gradlew assembleQa                     # minified like release, HTTP logging on
```

- Screenshots and screen recording work in every build. FLAG_SECURE was
  removed on 2026-09-24 by owner decision.
- Release builds sign with the building machine's debug key unless
  `SVCS_ANDROID_KEYSTORE` is set, and phones only accept updates with the same
  key. Do not publish an APK built anywhere except the owner's release
  machine until a real release keystore exists.
- On emulators, the software HEVC encoder caps near 512 px: use H.264 when
  checking resolution behavior. Emulator setup:
  [mobile/android/EMULATOR-GUIDE.md](mobile/android/EMULATOR-GUIDE.md).
- Do not rename or move `compress/CompressionWorker.kt`: WorkManager stores
  worker class names in its database and `proguard-rules.pro` keeps its
  constructor.
- New pure logic gets a JVM unit test next to its package (see
  `CompressionPresetsTest`, `RoiPlannerTest`, `SizeCalibrationTest`).

## Releases

One checklist covers both products:
[docs/RELEASE-CHECKLIST.md](docs/RELEASE-CHECKLIST.md). Everything up to the
tag can be done by anyone; tagging and publishing is the repo owner's call.
Since 3.0 both apps share one version and one tag (`v3.4.0`); older tags
(`v2.2.0-beta` desktop, `v1-beta` Android) were separate. An Android release
bumps `versionCode`/`versionName` in `mobile/android/app/build.gradle.kts`
plus a fastlane changelog (`changelogs/<versionCode>.txt`). Open gates such as code signing and the
Android keystore are in [docs/BLOCKERS.md](docs/BLOCKERS.md).

## Conventions

- **Branches.** `main` is the default branch and holds 3.4.0; open PRs into
  `main`. `area/*` branches (`area/ui`, `area/android`, `area/security`, ...)
  were per-area working branches during the course, and `chore/*` branches
  hold code quality waves. `mobile` has been idle since 2026-10-06. The old
  `dev` and `app` branches no longer exist.
- **Writing style.** ASCII hyphens only: no em or en dashes anywhere (code,
  comments, UI strings, docs, commit messages).
  `tests/repo/test_no_unicode_dashes.py` enforces it.
- **Comments explain why**, not what. Notable changes carry a short author
  line: `Author: Bloodawn (KheivenD), YYYY-MM-DD (context).` Keep existing
  author lines when editing.
- **Commits.** Imperative subject line, then a body that says why and what was
  verified. One concern per commit. AI-assisted commits end with the
  `Co-Authored-By:` and `Claude-Session:` trailers the tool provides. No force
  pushes, no history rewrites, no `--no-verify`.
- **Tests with behavior.** New behavior comes with a test; the bar is "if it
  broke, would anyone find out". Never skip or weaken a test to get green.
- **Generated files** are not edited by hand: `requirements.txt` (from
  `uv.lock`) and the Android `ui/theme/Color.kt` (from the design
  tokens, recoverable with `git show 4558c5e:mobile/design/tokens/colors.css`).
- **Security-sensitive code** (dashboard auth and CSRF, device tokens, the
  encryption code, the phone's TokenStore) changes only with a
  test that shows why, and `tests/security/` must stay green.

Organization choices behind the layout, for reference: docs are indexed by
reader need following [Diataxis](https://diataxis.fr/); the Android `ui/`
package is split by feature, as Android's
[app architecture guide](https://developer.android.com/topic/architecture/recommendations)
recommends for modularity; the Python side is a [src layout](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/)
package with a single import path, `surveillance.<area>`, shared by the source
run, the tests and the frozen build.

## Where to read next

- [docs/README.md](docs/README.md): the map of every document.
- [docs/architecture/SYSTEM-ARCHITECTURE.md](docs/architecture/SYSTEM-ARCHITECTURE.md) and
  [docs/research/RESEARCH.md](docs/research/RESEARCH.md): how the desktop system works and why.
- [mobile/android/STANDALONE-COMPRESSOR-ROADMAP.md](mobile/android/STANDALONE-COMPRESSOR-ROADMAP.md):
  the Android plan.
- [ROADMAP.md](ROADMAP.md): the team's Fall 2026 semester plan.
- [CONTRIBUTING.md](CONTRIBUTING.md): how to send a change.
