# SVCS: Selective Video Compression System

[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue)](LICENSE)
[![Release: v5.0.0](https://img.shields.io/badge/release-v5.0.0-orange)](https://github.com/Blood-Dawn/Video-compression_2026/releases/tag/v5.0.0)
[![Platforms](https://img.shields.io/badge/platforms-Windows%20%7C%20Android%2010%2B-brightgreen)](#download)

**Keep what moves. Drop the rest.**

SVCS watches security and surveillance footage, finds the parts where
something is happening, and spends the bits there. Empty hallways and parked
cars cost almost nothing. A person walking through the frame keeps full
detail. A Windows desktop app does the heavy work, and an Android app
records, compresses on the phone, and sends clips home over your own network.
It is free, open source, and runs on your own hardware with no account and no
cloud.

**[Open the interactive overview](https://claude.ai/artifact/Suq2KMZAohkr7gSqQpB3jk)**
(live mode demo, results, install, team). The same page lives in this repo at
[`docs/overview/index.html`](docs/overview/index.html), so you can open it
locally in any browser.

EGN 4950C Senior Design, Florida Atlantic University, Group 22. Sponsored by
the Defense Innovation Unit (DIU) / NIWC Pacific.

## Contents

- [What's in the repo](#whats-in-the-repo)
- [How it works](#how-it-works)
- [The four modes](#the-four-modes)
- [Results](#results)
- [The Android app](#the-android-app)
- [Security](#security)
- [Download](#download)
- [For developers](#for-developers)
- [Limits and what's next](#limits-and-whats-next)
- [The team](#the-team)
- [License](#license)

## What's in the repo

| Product | What it is |
|---|---|
| **Desktop app** (Python, Flask) | A local web dashboard at `http://localhost:5000` (HTTPS on 5443) that compresses files, a watch folder or live RTSP cameras. Keeps moving people and vehicles at high quality and compresses the static background hard. Windows installer. |
| **Android app** (Kotlin, Compose) | Compresses video on the phone with its hardware encoder, runs Smart Compress on device, pairs with a desktop by QR code and sends clips to it. |
| **Android Server Mode** | The same app turned into a camera: HLS live view, zones, line crossing and loitering alerts. |
| **SVCS Web** ([`web/`](web/)) | An optional, separate multi-user cloud companion (React, Supabase). It never runs compression, and the desktop and Android apps work the same without it. See [`web/README.md`](web/README.md). |

## How it works

1. **Ingest.** Files, a watch folder, RTSP cameras, or clips sent from the phone. Several streams can run at once.
2. **Find motion.** OpenCV MOG2 background subtraction marks what changed. CLAHE lifts contrast at night.
3. **Confirm it.** YOLOv8n on ONNX Runtime (on the graphics card when there is one) checks that the motion is a person or vehicle and not leaves or rain. Detections carry over 5 frames to save CPU.
4. **Encode by activity.** FFmpeg gets raw frames on stdin. Each segment with a detected person or vehicle is encoded at the mode's foreground CRF (Mode 0: 26, Mode 1: 18, Mode 2: 23, Mode 3: 38), and segments with nothing in them drop to CRF 40. For file inputs the output bitrate is capped at the source's own bitrate, so a file never grows. An optional ROI setting (x264 and x265 only) also lowers quality inside the frame for grid cells that have stayed static, through FFmpeg's `addroi` filter.
5. **Index and check.** Every clip lands in a SQLite index with its events. PSNR, SSIM and VMAF are available for benchmarks (`src/surveillance/telemetry/metrics.py`), and an optional VMAF target can pick the CRF for a file before it is encoded.

The codec is picked per mode: H.264 for Modes 0 and 1, SVT-AV1 for Modes 2
and 3, with NVENC when a supported GPU is present. Full detail:
[docs/architecture/SYSTEM-ARCHITECTURE.md](docs/architecture/SYSTEM-ARCHITECTURE.md).

## Search by description

The Search tab can rank clips by what they look like. Type "white pickup truck with a ladder rack" and press "Search by picture". A [SigLIP 2](https://huggingface.co/google/siglip2-base-patch16-224) model (Apache 2.0) runs on your own computer. It is a one time download of about 380 MB that only happens when you ask, and footage is never sent anywhere. Times, dates and camera names in the phrase work as exact filters.

It is a ranking, so the last results may not show what you asked for. On a 2 minute traffic camera sample cut into 30 clips, the right clip was in the first five results for 9 of 11 test phrases, and first for 4 of them. Indexing took about 30 seconds per 2 minutes of video on a 4 core machine.

## Automatic indexing

Once the search models are downloaded, new recordings are indexed by themselves: new clips are added to Search by picture, and finished videos get a Deep search scan, newest first. Older videos are left for you to scan by hand. The switch is on the Deep search tab. A scan you start yourself goes first.

With a graphics card this keeps up easily. On the CPU, a Deep search scan took 3 to 6 times the length of the video on a 4 core machine, so a camera that records all day will build up a queue. The newest recording is always taken next.

For headless and Docker installs, `SVCS_AUTO_INDEX=1` or `0` forces the switch, and `SVCS_INDEX_FOLDERS` names extra folders to watch (separated like `PATH`). Download the models with `python -m surveillance.engine.search.model_files`.

## Home Assistant and Frigate

If you already record with [Frigate](https://frigate.video), SVCS can copy the footage Frigate flags and let you search it, and can shrink its own copies. In Home Assistant, add `https://github.com/Blood-Dawn/Video-compression_2026` as an app repository. Setup and limits are in [homeassistant/svcs/DOCS.md](homeassistant/svcs/DOCS.md).

A second app, [SVCS compressor for Frigate](homeassistant/svcs_compressor/DOCS.md), keeps a much smaller archive of Frigate's footage. It has no dashboard, reads Frigate's files without changing them, does nothing until you turn it on, and also runs under plain Docker.

## Graphics card

On 64-bit Windows the AI models run on the graphics card through DirectML, which works with NVIDIA, AMD and Intel cards that support DirectX 12. There is nothing extra to install. Without such a card, or if the card fails during a job, they run on the CPU.

This covers detection, the pose check, Search by picture, Deep search and Real-ESRGAN General. The plate reader's small models and motion detection stay on the CPU. Video encoding uses the card when you pick an NVENC codec.

Set `SVCS_DEVICE=cpu` to keep the models on the CPU, or `SVCS_GPU_ID=1` to use a second card.

Measured speed-ups by video size are in [docs/GPU.md](docs/GPU.md).

## The four modes

| Mode | Keeps | Use it when |
|---|---|---|
| **0** Every frame | The whole video. Objects at high quality, background at low quality. | You need a complete record. The safe default. |
| **1** Active only | Only the stretches with motion. | Long quiet periods, such as an empty lot overnight. |
| **2** Objects + plate | One clean background plate, then only the moving objects on top. | You want a watchable scene at a fraction of the size. |
| **3** Objects only | Just the object pixels. | You only care about who and what came through. |

## Results

- **Hallway clip, Mode 3:** 12.1 MB down to 0.13 MB. Only the people are stored.
- **CDnet 2014, Mode 0, all 52 clips:** 1,400.4 MB down to 1,004.2 MB, 28.3% smaller while keeping every frame. Data: [`docs/measurements/all_videos_mode0_20261108.csv`](docs/measurements/all_videos_mode0_20261108.csv).
- **CDnet 2014, Modes 2 and 3:** 6 to 16 times smaller than standard compression, on an ordinary PC with no GPU.

Average Mode 0 saving by CDnet category:

| Category | Smaller by |
|---|---|
| Thermal | 45.3% |
| Baseline | 40.9% |
| Intermittent motion | 36.8% |
| Shadow | 34.4% |
| Bad weather | 32.8% |
| PTZ | 31.1% |
| Camera jitter | 28.9% |
| Low framerate | 28.7% |
| Night | 28.2% |
| Turbulence | 22.7% |
| Dynamic background | 22.1% |

## The Android app

- **On-device compression** with Jetpack Media3 Transformer, quality presets and size limits for chat apps and email. Output lands in `Movies/SVCS`.
- **Smart Compress** runs YOLOv8n as a 3.3 MB INT8 LiteRT model on the phone and compresses harder when nothing important is in the frame.
- **QR pairing.** The desktop shows a QR code with its address, a one time token and its certificate fingerprint. The phone scans it (CameraX and ZXing) and pins that certificate.
- **Send to desktop.** Uploads go up in chunks through WorkManager and resume after interruptions. In testing, a 75 MB upload force stopped at 43% resumed and finished byte for byte. The desktop shows which phone sent each clip.
- **Server mode** turns an old phone into a camera with HLS live view, zones and alerts.
- Android 10 and newer (minSdk 29, target 35). No ads, analytics or trackers.

## Security

- **AES-256-GCM** for encrypted exports (12 byte nonce, 16 byte tag), key from PBKDF2-HMAC-SHA256 at 600,000 iterations.
- **Certificate pinning** on the phone from the pairing QR code.
- **SSRF and webhook tests** keep alert hooks from reaching where they shouldn't.
- The dashboard listens on your local network by default and refuses to start there without a login (`--username`/`--password`, or `--no-auth` to opt out). Other devices reach it over HTTPS on port 5443 with a self-signed certificate. Plain HTTP on port 5000 answers only on this computer, because the login is HTTP Basic Auth and would cross the network in cleartext. Docker and similar setups can opt back in with `--http-on-network`. On a network you don't trust, run `--host 127.0.0.1` and reach it through a VPN such as WireGuard or Tailscale.

## Download

**Mac (Apple Silicon).** Download `SVCS-5.0.0-macOS-arm64.zip` from the same
release, run `brew install ffmpeg` once, then right click SVCS and choose Open.

**Windows desktop.** Download `SVCS-Setup-5.0.0.exe` from the
[v5.0.0 release](https://github.com/Blood-Dawn/Video-compression_2026/releases/tag/v5.0.0),
or install from PowerShell in one line:

```powershell
irm https://raw.githubusercontent.com/Blood-Dawn/Video-compression_2026/main/installer/Install-SVCS.ps1 | iex
```

The installer is not code signed yet, so first check the download against
`SHA256SUMS.txt` on the release page (the one-line installer checks it against
`SHA256SUMS.txt` itself and stops on a mismatch). Windows SmartScreen will then warn ("More info", then
"Run anyway"). Full instructions: [docs/releases/INSTALL.md](docs/releases/INSTALL.md).

**Android.** Download `svcs-mobile-v5.0.0.apk` from the same release
(`svcs-mobile-v5.0.0-universal.apk` for 32 bit phones and emulators). It is sideloaded, so allow installs from
your browser or file manager when Android asks.

## For developers

```bash
uv sync --frozen
uv run python run_gui.py --host 127.0.0.1   # Windows opens the SVCS window; elsewhere http://localhost:5000
```

Needs FFmpeg on your PATH. Android builds need JDK 17 and Android SDK 35 and
run from `mobile/android` (`cd mobile/android && ./gradlew testDebugUnitTest`,
`./gradlew assembleRelease`). The 3.4 release
passed 2,761 desktop tests and 172 Android unit tests.

[DEV.md](DEV.md) is the developer guide (layout, setup, tests, packaging,
releases). [CONTRIBUTING.md](CONTRIBUTING.md) covers how to send changes, and
[docs/README.md](docs/README.md) maps the rest of the documentation.

## Limits and what's next

- Security camera mode was tested on an emulator with 1 minute clips. Long runs on real phones are next.
- The Windows installer is unsigned for now. Code signing is planned.
- The optional Real-ESRGAN upscaler comes from Tencent ARC Lab. Leave it off where sourcing rules matter.
- Planned: benchmarks on low power boards (Raspberry Pi 5, Intel N100), and better detection in dark footage.

## The team

| Name | GitHub | What they built |
|---|---|---|
| Kheiven D'Haiti | [@Blood-Dawn](https://github.com/Blood-Dawn) | Project lead. Framework scaffold, pipeline, YOLO gate, night mode CLAHE, dashboard, Android app, security, CI, installer, merges |
| Riley Roberts | [@sRileyRoberts](https://github.com/sRileyRoberts) | Modes 0 to 3, split screen demo, zone editor |
| Jorge Sanchez | [@sanchez-jorge](https://github.com/sanchez-jorge) | Dual CRF ROI encoder, watch folder, multi RTSP, MOG2 vs KNN study, 1 hour stress test, upload worker |
| Victor De Souza Teixeira | [@victort29](https://github.com/victort29) | Quality metrics, Real-ESRGAN option, CBC to GCM encryption, SSRF and webhook tests |
| Ashleyn Montano | [@ashleyn07](https://github.com/ashleyn07) | SQLite database, schema, queries, MOG2 tuning |

Faculty advisor Dr. Kalva. Sponsor and project advisor Cody K. Hayashi,
DIU / NIWC Pacific.

## License

GNU AGPL-3.0 (see [LICENSE](LICENSE)), for the desktop app and the Android app
alike. The bundled YOLOv8n weights are AGPL-3.0 (Ultralytics), and the app's
fonts are SIL OFL 1.1. There is no paid or commercial edition.

### Plate reader credit

The optional "Brazilian plates" reader (Tools, Plate reader) was trained on
RodoSol-ALPR, introduced by R. Laroca, E. V. Cardoso, D. R. Lucio, V. Estevam
and D. Menotti in ["On the Cross-dataset Generalization in License Plate
Recognition"](https://doi.org/10.5220/0010846800003124), VISAPP 2022. It is
shared with permission, with credit, for non-commercial use. The AGPL does not
cover that model: see [models/rodosol/NOTICE.md](models/rodosol/NOTICE.md).
