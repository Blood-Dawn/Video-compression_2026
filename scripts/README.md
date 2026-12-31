# scripts/

Helper scripts for the desktop app and the repo. They are grouped by purpose: `dev/` (setup, tests, checks), `release/`
(versions, requirements, installer validation), `bench/` (benchmarks and research),
`data/` (datasets and planner). Run them from the repo root
(`uv run python scripts/<group>/<name>.py` for Python ones). The Android app has its
own tooling under `mobile/android/` (Gradle, `verify-toolchain.ps1`).

## Setup and everyday use

| Script | What it does |
|---|---|
| `dev/setup_new_pc.ps1` | Windows dev setup: installs uv and FFmpeg if missing, `uv sync --frozen`, checks the core imports. |
| `dev/check_deps.sh` | Linux/macOS readiness check: uv, FFmpeg, the locked environment, core imports. |
| `dev/start.ps1` | Launch the dashboard from source with the `enhance` extra. |
| `dev/demo.sh` | Run the pipeline CLI on a test clip with a live preview. |
| `dev/run_tests.ps1`, `dev/run_tests.sh` | The reference full test run: sync extras, run pytest, log to a file. |
| `dev/feature_test.py` | Run every SVCS feature for real in a sandbox and report PASS, FAIL or SKIP (`--list`, `--only`, `--download`, `--pytest`, `--ui`). |
| `dev/verify_mobile.ps1` | Build the Android debug APK, install it on a device or emulator, launch it, and fail non-zero unless the app reaches MainActivity and stays up with a clean logcat. `-StartEmulator` boots the `svcs_test` AVD for you. Exit codes are documented in the script header. |
| `dev/install_plates.ps1` | Install the ONNX plate reader into the core environment with `--no-deps` (see the pyproject `[plates]` note). |

## Repo maintenance

| Script | What it does |
|---|---|
| `release/export_requirements.py` | Regenerate `requirements.txt` from `uv.lock` (`--check` to verify). |
| `dev/check_doc_links.py` | List Markdown links and repo paths that no longer resolve. |
| `dev/complexity_ratchet.py` | Fail when a function above complexity 15 is new or got worse than `dev/complexity_baseline.json` (needs radon). |
| `dev/pipeline_characterize.py` | Run run_pipeline on a real clip in every mode and compare sizes, hashes and detection counts before and after a refactor (`run`, then `compare`). |
| `data/update_planner.py` | Keep the Fall 2026 planner CSV and Markdown in `docs/project-records/` in sync. |
| `release/stamp_release_version.py` | Stamp one release version into pyproject.toml, uv.lock, the Inno Setup file, Install-SVCS.ps1 and `APP_VERSION` (`--check` to verify). |
| `release/download_enhance_models.py` | Fetch the super-resolution weight files from their upstream sources. |
| `release/export_onnx_models.py` | Convert the pinned Real-ESRGAN General and pose weights to ONNX (needs the `torch` and `onnx-export` extras). |
| `dev/pentest_probe.py` | In-process pentest probes against the dashboard with LAN-style requests; the exit code is the number of findings. |
| `release/winget_validate.ps1` | Validate the winget manifests; `-Recompute` rehashes a built installer. |

## Benchmarks, data and research

| Script | What it does |
|---|---|
| `train/virat_frames.py` | Build training frames from VIRAT videos and labels, with a larger teacher model filling unlabelled cars and people. |
| `train/city_frames.py` | Add city scenes to those frames: openly licensed COCO street photos and CC BY footage. |
| `train/train_detector.py` | Fine-tune the Deep search detector on those frames and export it to ONNX (needs `torch`, `transformers`, `scipy`, `onnx` in a separate environment). |
| `train/eval_detector.py` | Score two or more detector files as Deep search runs them, on held out VIRAT cameras and MOT17. |
| `bench/run_benchmark.py` | Selective compression vs plain H.264 on one clip or category. |
| `bench/run_full_test_matrix.py` | Many scenes, methods and warmups in one pass, compared against an older CSV. |
| `bench/run_all_cdnet.py` | MOG2 and KNN over every CDnet 2014 scene (uses `bench/demo_detection.py`). |
| `bench/demo_detection.py` | Side-by-side original / mask / boxes images and a foreground coverage report. |
| `bench/benchmark_enhancer.py` | CPU cost of the super-resolution enhancer per frame and per ROI. |
| `bench/test_sr_honest.py` | Does super-resolution beat bicubic on real footage? PSNR/SSIM plus cost. |
| `data/convert_cdnet_to_mp4.ps1` | Turn CDnet image sequences in `data/dataset` into MP4s. |
| `data/pull_traffic_footage.py` | Record public traffic-camera HLS streams for offline tests. |
| `data/render_virat_overlays.py` | Draw VIRAT annotations as preview videos. |
| `dev/fuzz_ingest_upload.py` | Adversarial and mutation fuzzing of the upload and ingest paths. |
| `dev/eval_plates.py` | Score a plate detector and reader pair on a local copy of RodoSol-ALPR (not included, academic and non commercial use). |
| `dev/eval_plates_us.py` | Compare the general and Brazilian plate readers on the United States plates of openalpr/benchmarks (not included). |

## archive/

Finished one-off scripts kept for the record, not maintained:
`merge_team_prs.ps1` merged the Spring 2026 team PRs #8 to #10 into the old
`dev` branch.
