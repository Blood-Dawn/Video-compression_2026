# Blockers and owner actions

Things that gate a fully "done" public release but are not code defects: the
kind of item that needs an owner decision, a paid resource, or time, rather
than a fix a contributor can just make.

## Open

### SVCS Web companion dashboard (reviewed and adversarially tested; not yet merged or live)

Kheiven's own initiative, outside the Fall 2026 roadmap the rest of the team
is executing: a multi-user cloud dashboard (Supabase Auth + Postgres RLS for
admin/operator/guest roles, deployed to Netlify) so more than one person can
each see their own synced job history. Full plan, what's already sketched,
and what real engineering is still needed:
`docs/plans/WEB-DASHBOARD-PLAN.md`.

Status as of this entry: the unreviewed `draft/web-dashboard` scaffold has
been raided, rewritten, and adversarially tested on branch
`claude/svcs-web-dashboard` (a PR against `mobile` follows this commit). What
changed: three real RLS holes were found and fixed against a real local
Postgres, not just read and assumed correct (an admin-policy infinite
recursion bug, a role self-escalation path, and a secret-readback gap, see
`web/SECURITY.md`); rate limiting, ESLint/Prettier, a GitHub Actions CI
workflow, an admin role-management UI, and a Playwright smoke test were all
added; a react-router-dom CVE was patched. See `web/README.md` and
`web/SECURITY.md` for the current, real state, including what has explicitly
NOT been tested yet (the live Supabase project itself, the Edge Function
under a real Deno runtime, an external network penetration test).

Still needed before this is genuinely production-ready: a human reviewing
and merging the PR, deploying the `ingest-job` Edge Function to the live
project (needs Supabase CLI access this session did not use), and pointing
Netlify's deploy at the merged branch instead of `draft/web-dashboard`.
Nothing here should be treated as done or live yet.

### Code signing cert (blocks: a signed v2.2.0-beta or later release)

The signing step itself is wired and tested: `installer\build.ps1 -Sign`
signs both the bundle exe and the installer via `signtool` (SHA-256 digest,
RFC3161 timestamp), reading the certificate from the environment
(`SVCS_SIGN_CERT` / `SVCS_SIGN_THUMBPRINT` + `SVCS_SIGN_PASSWORD`) so no
secret ever lives in the repo. What's missing is the certificate itself.

A free option for open-source projects: [SignPath.io](https://signpath.io)
issues no-cost code-signing certificates to qualifying OSS projects (an
active public repo, a real release process, and a maintainer willing to go
through their review). `docs/RELEASE-CHECKLIST.md` documents the signing
step; this entry is the reminder that it is currently exercised in
unsigned/degraded mode because no cert is configured, not because it is
broken.

Owner action needed: apply to SignPath (or acquire a commercial cert),
then set `SVCS_SIGN_THUMBPRINT` (or `SVCS_SIGN_CERT` + `SVCS_SIGN_PASSWORD`)
in the build environment and re-run `build.ps1 -Sign -Installer`.

### v2.2.0-beta desktop exe was stale relative to `mobile` (resolved 2026-09-26)

`dist/SVCS-Setup-2.2.0.dev0.exe` (the artifact attached to the GitHub
v2.2.0-beta release) was built 2026-08-17 from an old commit, missing the
chunked resumable upload, zone/behavior events, job registry, mobile push,
the webhook emitter, and the SEC-017 SSRF fix. Rebuilt 2026-09-26 from
`mobile` (the branch this work actually lands on; `main` trails it and
was never the right release source, see `docs/RELEASE-CHECKLIST.md`) at
commit `7f3ac24`: `dist/SVCS-Setup-2.2.1.dev0.exe`, full test suite
green (1787 passed, 9 environment-only skips), smoke test passed against
127.0.0.1:5000. Still owner-gated for the actual tag and GitHub Release
publish step.

### Android release keystore (blocks: F-Droid/IzzyOnDroid, any update path)

Mobile release builds fall back to the debug key of whatever machine builds
them when `SVCS_ANDROID_KEYSTORE` is unset (see `mobile/android/app/build.gradle.kts`).
Every APK so far was built on the owner's Windows machine, so phones only
accept updates built there, and a CI- or cloud-built APK will refuse to
install as an update. Owner action: create a release keystore, back it up
somewhere safe (losing it means users must uninstall to update), and set the
four `SVCS_ANDROID_*` variables on the release machine.

### Team emails in public git history

`week3.local.json` and scripts/team-emails.local.json (teammates' email
addresses) were committed before commit ce6490f untracked them, so they are
still readable in the public history. Removing them needs a history rewrite
and a force push, which is the owner's call (and invalidates every clone).

### FLAG_SECURE scope on the phone app (decided 2026-09-24)

Decided: removed entirely. Screenshots and screen recording now work on
every screen, including Server Mode. The `-PsvcsAllowScreenshots` build flag
is gone with it. The pairing token is still encrypted at rest in TokenStore.

### Sample clips for the installer's `-Samples` option

`installer/Install-SVCS.ps1` downloads two CDnet clips from
`data/samples/cdnet_mp4/baseline/` through GitHub's LFS media URL, but no
branch has those files committed (only the README), so that step cannot
succeed. Owner action: commit the two clips with LFS, host them on a
release, or drop the option.

## Resolved


- Release-checklist, release-notes, and this blockers doc did not exist on
  `main` even though `tests/repo/test_release_artifacts.py`,
  `tests/repo/test_signing_step.py`, and `tests/repo/test_version_consistency.py`
  assumed they did (referencing the older `v2.1.0-beta` tag). Written
  2026-09-21 and repointed at the actual current tag, `v2.2.0-beta`.
- The two blockers files (`docs/BLOCKERS.md` for current gates and
  `docs/BLOCKERS.md` for the June to September register) were merged
  into this one on 2026-09-24, so every reference points at one place.

## Register (June to September 2026)

The running log from the autonomous v2 build onward, moved here unchanged
from `docs/BLOCKERS.md`. Items marked done are kept as the record of
when each gate cleared; the open gates above are the current summary.

This file tracks items the autonomous build could not complete on its own  - 
hard gates (🚦) that need the owner, and anything that needs a decision,
credential, or environment the agent doesn't have. The agent does everything
possible up to each gate, records exactly what's needed here, and keeps going.

Author: Bloodawn (KheivenD), 2026-06-02 (autonomous v2 build).

---

### Items logged as open in the register

#### TASK 4.11 - mobile-only GitHub release, prep complete, awaiting owner (2026-09-22)

Week 4's owner task: cut a release carrying just the Android APK, tagged
apart from the desktop `vX.Y.Z` sequence. Same gate as every other release
in this file - **the agent does not tag or publish** - so this is prep only.

| Item | Status |
|------|--------|
| Release APK build | Done: `./gradlew assembleRelease` on `mobile/android`, BUILD SUCCESSFUL, R8/ProGuard minification exercised (not just debug). |
| Smoke test | Done: installed on a fresh android-35 `google_apis` x86_64 emulator, launched, stayed alive, no `FATAL`/`AndroidRuntime` in logcat. |
| Renamed artifact + checksum | Done: `SVCS-Mobile-0.9.0-beta.apk` + `SHA256SUMS.txt`, both next to the build output on the release machine (`app/build/outputs/apk/release/`). |
| Draft release notes | Done: `docs/releases/release-notes-mobile-v0.9.0-beta.md`. |
| Checklist | Done: `docs/RELEASE-CHECKLIST.md` gained a "Mobile-only release" section so this is repeatable next time. |

**Owner action:** attach `SVCS-Mobile-0.9.0-beta.apk` and `SHA256SUMS.txt` to
a new GitHub Release, tag it `mobile-v0.9.0-beta`, mark it a pre-release, and
publish. Nothing here is blocked on code - only on the human publish action,
same as TASK 5.4 below.



#### R4 Phase 5 - ONNX plate reader: install recipe + maintenance (2026-07-04)

The plate reader now defaults to the ONNX ALPR stack (fast-plate-ocr +
open-image-models, MIT, torch-free), which installs alongside opencv-contrib in
ONE env (validated: docs/testing/PLATES-VALIDATION.md). Residual owner/maintenance items:

| Item | Why | Action |
|------|-----|--------|
| `--no-deps` is not resolver-enforced | fast-plate-ocr / open-image-models pin `opencv-python-headless`; we install them with `--no-deps` so the contrib cv2 is used instead. A version bump can change their cv2/numpy expectations without the resolver catching it. | Re-run `scripts/dev/install_plates.ps1 -Verify` after any upgrade of those packages; re-audit their `Requires-Dist`. |
| Bundling models in the exe | The default ONNX weights download from the Hugging Face hub on first use. Bundling them in the installer needs each model's individual license checked (the frameworks are MIT but weights may differ). | Owner verifies model licenses, then adds the model files to the PyInstaller `datas` + `hiddenimports` (fast_plate_ocr, open_image_models, rich) for an offline-capable plate build. |
| EasyOCR legacy path | Still supported but requires a separate venv (its opencv-python-headless clobbers contrib). | Documented in pyproject `[plates]`; prefer the ONNX recipe. |

#### R4 Phase 3 - competitor-gap features deferred (2026-07-04)

Phase 3 (docs/research/RESEARCH-COMPETITORS.md) implemented the #1 table-stakes gap
(retention / disk-budget / auto-purge). These verified-but-deferred gaps are
recorded here rather than silently dropped:

| Item | Why deferred | Proposed approach |
|------|-------------|-------------------|
| Outbound webhook / MQTT / email on events | Real gap (Frigate MQTT, On-Guard). A safe outbound webhook needs SSRF guarding (post-to-internal-host risk); MQTT needs a broker dependency the local-first installer avoids. | A single opt-in outbound webhook: JSON POST on job-complete / purge, target URL vetted through the existing `path_safety` host checks (block link-local / metadata). Add after the Phase 4 split so it lands in the SERVER build only. |
| Timeline review UI | Also deferred in Phase 1 (docs/research/RESEARCH-UIUX.md finding 5/7). Large front-end effort; the Phase 4 shell change will move the goalposts. | Revisit post-split with Frigate/XProtect two-track timeline patterns. |
| Multi-user / RBAC + built-in HTTPS/TLS | Single-node local-first tool; the documented production answer is a reverse proxy (nginx/Caddy) which also terminates TLS. Full RBAC would make SVCS a VMS. | Document the reverse-proxy pattern in the SERVER build's getting-started (Phase 4); do not build in-app RBAC. |
| ONVIF Profile G recording/replay server | Would turn a compressor into a full VMS - out of scope. | Not planned. |

#### Security audit - deferred items (2026-06-21)

The security audit (`docs/security/SECURITY-AUDIT.md`) fixed every Critical/High and the
cheap Medium/Low findings this session. Genuinely-deferred items:

| Item | Severity | Why deferred | Proposed approach |
|------|----------|--------------|-------------------|
| Dev/notebook dependency CVEs | Medium | `pip-audit` flagged jupyter-server, jupyterlab, mistune, notebook, tornado, bleach, basicsr, idna - all DEV/notebook-only deps, not imported by the runtime app or shipped in the installer. The runtime ones (cryptography, urllib3) were bumped (SEC-008). | Bump the notebook stack in a dedicated `uv lock --upgrade-package` pass when the notebooks are next touched; they are not in the frozen app. |
| External network penetration test | n/a (process) | A sandboxed code-level pass ran 2026-09-25 in an isolated container (no live network, no production instance touched) and found SEC-017 (see below). A second pass, 2026-10-03, used a repeatable local probe (`scripts/dev/pentest_probe.py`) against the app's own HTTP surface rather than a live LAN bind, and found two more: PT-01 (a device token could factory-reset the server via `/api/setup/reset`) and PT-02 (no anti-framing headers, so a hostile page could iframe the dashboard and ride the browser's cached Basic-Auth credential). Both are fixed - see `docs/security/PENTEST-2026-10-03.md`. A pentest against a real, live-network deployment is still unmet. | Owner runs a pentest against a real deployment before any public/production rollout. |
| Fuzzing the video-ingest / ffmpeg path | n/a (process) | A real fuzzing campaign (AFL/boofuzz) needs dedicated tooling + time and is not deterministic in CI. | Owner runs a fuzzing pass on the upload/watch-folder/thumbnail path with malformed media corpora. |
| Live RTSP/ONVIF camera-path testing | n/a (process) | Needs a real camera or a running MediaMTX server; hardware/timing dependent. | Owner exercises the live camera path manually (see `docs/testing/FEATURE-AUDIT.md`). |

The CI-safe core (path traversal, SQLi, XSS, CSRF, auth, crypto, delete-original
safety, SSRF input guard, supply-chain pins) is covered by `tests/security/`.

#### Security audit - sandboxed pentest pass (2026-09-25)

Follow-up pass requested as "pentest the app, make a sandbox and install the
tools." Run against an isolated clone of the repo in a throwaway container
(nmap/nikto/sqlmap/testssl.sh/gobuster installed; nmap could not scan in this
sandbox and was dropped for curl/nikto), never against the owner's real
deployed instance. Full write-up: `docs/SECURITY.md`, "Pentest pass - 2026-09-25
(sandboxed)". One new finding:

| Item | Severity | Why deferred | Proposed approach |
|------|----------|--------------|-------------------|
| SEC-017: DNS-rebinding TOCTOU bypass of `is_safe_push_url()` (`src/surveillance/events/push_notify.py`, reused by `src/surveillance/events/event_webhook.py`) | Medium (fixed 2026-09-26) | The guard validated one DNS resolution of the target hostname; the actual outbound request re-resolved the hostname independently, so an attacker-controlled DNS answer could differ between the two lookups and bypass the SSRF block. Proven locally with a mocked resolver, not a live network attack. | Fixed: `validate_push_url()` now returns the addresses it approved and `pin_resolution()` pins the actual connection to them for the request's lifetime, so only one resolution is ever in effect. See `tests/security/test_dns_rebinding.py` and `docs/SECURITY.md` SEC-017. |

Re-verified as still holding with no regressions: CSRF coverage of the
update/webhook routes, SEC-002/003/004 path-traversal fixes, the
auth failed-login lockout, and device-token privilege separation. See
`docs/SECURITY.md` for the full list.

#### External pentest pass + PT-01/PT-02 fixes (2026-10-03)

Follow-up external-facing pass (planner 3.14), using a repeatable probe script
(`scripts/dev/pentest_probe.py`) run against the app's own HTTP surface rather
than a live network target. Full write-up: `docs/security/PENTEST-2026-10-03.md`.
Two findings, both fixed the same day:

| Item | Severity | Why open | Fix |
|------|----------|----------|-----|
| PT-01: a device token could factory-reset the server | High | `/api/setup/reset` deletes `device_tokens.json` (every paired phone's credential) but, unlike the token-management routes, accepted a Bearer device token instead of requiring the dashboard password. A stolen or leaked phone token could unpair every other phone. | `api_setup_reset` now calls the same `_require_password_auth()` guard the token-management routes already use, refusing a Bearer token with 403. See `tests/server/test_reset.py`. |
| PT-02: no anti-framing headers | Medium | The SEC-001 CSRF guard checks the request's Origin, which a same-origin clickjack (the dashboard loaded in a hidden iframe on a hostile page) never fails, so a tricked click could still ride the browser's cached Basic-Auth credential. | `src/surveillance/server/security/security_headers.py` sets `X-Frame-Options: DENY`, `Content-Security-Policy: frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, and `Referrer-Policy: same-origin` on every response. See `tests/server/test_security_headers.py`. |

One further item this pass surfaced that is NOT yet fixed:

| Item | Severity | Why open | Proposed approach |
|------|----------|----------|-------------------|
| `events.jsonl` persists every key it is given | Low (latent) | `event_log.append_events()` does `rec = dict(ev)` and writes it verbatim; there is no allowlist, so any extra field a caller (or a future detector) attaches to an event dict is written to disk unfiltered. Nothing exploits this today, since every current caller only ever attaches the documented fields, but it is a latent trap for whatever reads events next. | Give `event_log.py` its own explicit field allowlist (mirroring the one `event_webhook.py` already applies before sending a payload off-box) and apply it in `append_events()` before the `json.dumps` call, so the on-disk log and the outbound payload are both bounded by the same contract. |

#### R3.2 distribution - owner-gated / owner-verified (2026-06-21)

R3.1 (auto-compress) is fully implemented and tested. R3.2 (terminal/winget
distribution) is built, but parts are NOT pytest-coverable and need the owner:

| Item | Why gated | What's ready | Owner action |
|------|-----------|--------------|--------------|
| **winget public submission** | submission is the owner's GitHub action; Microsoft prefers a code-signed installer | `installer/winget/` manifest (3 files), `scripts/release/winget_validate.ps1`, `docs/releases/winget-submission.md`, structural test green | publish a Release with the asset, run `winget_validate.ps1 -Recompute` to fix the SHA, then `wingetcreate submit` (steps in winget-submission.md) |
| **winget InstallerSha256** | must match the EXACT released asset | SHA computed against the current `dist/` installer. **STALE as of 2026-07-16:** the manifests now say 2.2.0.dev0 (to match pyproject, which the version-bump commit missed) but the SHA still belongs to the 2.1.0.dev0 asset, since no 2.2.0 installer has been built. The structural test only checks the 64-hex format, so it cannot catch this. | rebuild the installer for the current app, then `pwsh scripts/release/winget_validate.ps1 -Recompute`, BEFORE any winget submission |
| **Install-SVCS.ps1 GUI** | a WPF window cannot be pytest-tested | script parses, `-DryRun`/`-NoGui` verified, structural test (8) green | run it once on Windows and confirm the window + each component |
| **PSScriptAnalyzer lint** | analyzer not in the CI env | scripts written clean; Write-Host suppressed via attribute | `Install-Module PSScriptAnalyzer; Invoke-ScriptAnalyzer installer/Install-SVCS.ps1, scripts/release/winget_validate.ps1` |

These are honest gaps, not fake-tested: the manifest is validated structurally
(`tests/repo/test_winget_manifest.py`) and the script is parse-checked + structurally
tested (`tests/repo/test_install_script.py`), but the live `winget validate`, the WPF
window, and the public submission are owner-run.

**Frozen build verified (2026-06-21).** The PyInstaller bundle was rebuilt for R3
(`installer/build.ps1 -SkipSmoke`, `dist/SVCS/SVCS.exe`, 91 s) and smoke-tested:
the AUTO-COMPRESS tab is in the served HTML, `autocompress.js` is served, the
`/api/autocompress/status` and `/api/library/videos?kind=compressed` endpoints
respond, and a real clip was auto-compressed through the FROZEN bundled pipeline
into `<output>/compressed/` and then listed in the frozen Library compressed
view. So R3.1 works in the frozen app.

**Inno installer `.exe` rebuild = owner step (Inno not in the dev env).** This
environment has no `iscc` (Inno Setup 6), so the packaged `SVCS-Setup-*.exe` was
not rebuilt here; only the frozen bundle was. The winget `InstallerSha256`
currently reflects the pre-R3 installer and MUST be recomputed against the
freshly built+published asset: install Inno Setup 6, run
`. .venv\Scripts\Activate.ps1; installer\build.ps1 -Installer`, then
`pwsh scripts\release\winget_validate.ps1 -Recompute`.

#### ✅ AUTONOMOUS RUN COMPLETE - every non-gated task M1 → M5b is done (2026-06-03)

All non-gated tasks are implemented, tested green, committed, and pushed to
`app`. Final suite: **857 passed, 4 skipped** (3 webcam + 1 opt-in Docker build).
Done: **M1** 1.1-1.6 **+ 1.7** (Upload tab); **M2** 2.1-2.4 (installer 210 MB);
**M3** 3.1, 3.2 (3.3 optional-deferred); **M-CAM** 1-4; **M4** 4.1, 4.4, 4.2
(Docker image built + served + auth-verified); **M5** 5.1, 5.2, 5.3 (+5.4 prep);
**M5b** 5b.2 (AppImage, CI-built) + 5b.1 step (signing wired).

**Everything that remains is GATED on the owner - nothing is blocked on code:**

| Task | Why gated | What's ready | Owner action |
|------|-----------|--------------|--------------|
| **5.4** publish beta | human tags/publishes | RELEASE-CHECKLIST + draft notes | build on a release box, tag `v2.1.0-beta`, publish pre-release |
| **5b.1** Windows signing | needs a cert | `build.ps1 -Sign` wired | get a cert (try SignPath OSS), set env vars, build `-Installer -Sign` |
| **5b.2** AppImage publish | publish is owner's | build.sh + CI build+smoke green | confirm the AppImage CI job, attach artifact to the Release |
| **5b.3** macOS dmg | needs Apple cert + a Mac | - (deferred per plan) | provide Apple Developer cert; build/notarize on macOS |
| **3.3** adaptive bitrate | optional / defer | building blocks exist | say "go" if wanted |
| **6.1 / 6.2** Rust spike | explicit go-ahead, on `kdev` | - | say "go" to start the measured spike |

Details for each gate are in the sections below.

#### (historical) Open items at the M2 boundary

**No hard gates hit yet.** The run completed all of M1 (TASK 1.1-1.6) - green
and pushed - and paused at the M2 boundary (not a gate; a deliberate stop before
high-risk ML-parity work in a long session). The first gates appear at M5
(publishing) and M5b (signing).

#### Execution status (updated 2026-06-03): M1 + M2 complete; M3 in progress

Done & pushed: **all of M1 (1.1-1.6)**, **all of M2 (2.1 ONNX, 2.2 torch-optional,
2.3 FFmpeg, 2.4 Inno installer)**, and **M3 TASK 3.1 (surveillance presets)**.
Suite green (702 passed). Slim installer **SVCS-Setup-2.0.0.dev0.exe = 210 MB**.

**Next: TASK 3.2 (content auto-detection, rule-based).** Depends on 3.1 (done).
- New `src/surveillance/engine/pipeline/content_detect.py`: analyze the first ~30 s of a clip,
  extract foreground-area ratio (reuse MOG2 output), scene-change rate, motion
  variance, resolution, fps, luma/colour, audio presence; a small decision tree
  maps to a recommended preset *key* from `surveillance/engine/pipeline/presets.py`
  (very-low-foreground+static → continuous_cctv; sparse motion → motion_event/
  doorbell; busy multi-object → active_scene). NOT a CNN; keep the interface
  swappable. Add a `/api/detect_content` route (or extend presets_bp) returning
  the recommended preset key + the signals - bumps the route guard tests to 50.
- `tests/engine/test_content_detect.py`: a CDnet surveillance clip → continuous_cctv;
  provide a tiny synthetic fixture so CI exercises the logic without LFS clips.
- The CDnet clips are present locally (data/samples/cdnet_mp4/...).

Then M-CAM (ONVIF/watch-folder), M4 (watch-folder hardening, dashboard auth,
Docker), M5 (download page, opt-in stats, docs, 🚦beta), M5b (🚦signing, Linux
AppImage, 🚦macOS).

**Deferred by the plan (not a gate): TASK 3.3 - adaptive per-segment bitrate.**
The master plan marks it *optional / build only if the owner wants it now,
otherwise log as a future enhancement.* No owner signal is available in this
autonomous run, so it is **logged as a future enhancement and skipped**, per the
plan's own instruction. If picked up later: per-segment automatic CRF on
detected content behind an "Advanced" toggle, with a test asserting it never
produces a larger file than the static preset on the CDnet clips. The building
blocks now exist (content_detect signals + the preset registry).

---

#### (historical) Execution status: M2 TASK 2.1 + 2.2 DONE

- **TASK 2.1 (ONNX detection backend):** done + parity-tested. Real-ESRGAN ONNX
  deferred (see `docs/build/onnx-models.md`).
- **TASK 2.2 (default ONNX, torch optional):** done. torch/torchvision/
  ultralytics → `[torch]` extra; `ObjectFilter` default backend is now
  onnx-first; `svcs.spec` excludes torch/CUDA/Real-ESRGAN. **Slim bundle
  measured: 4632 MB → 339 MB**, smoke green, ONNX detection bundled. Suite green
  (662). The test runner + CI add `--extra torch`.

**Next: TASK 2.3 (bundle LGPL FFmpeg) and TASK 2.4 (Inno Setup installer).**
- 2.3 has no deps (parallel-able): vendor a pinned LGPL FFmpeg binary, resolve
  ffmpeg from the bundle first then PATH, add a `docs/build/ffmpeg-licensing.md`
  (LGPL/GPL/x264/x265 matrix), and a test asserting the app finds the bundled
  ffmpeg when PATH lacks it. The current code shells out to `ffmpeg` on PATH
  (e.g. roi_encoder, hls_runner) - add a single resolver in `src/utils/` and
  route those callsites through it.
- 2.4 (depends 2.2, 2.3, 1.6): write `installer/svcs.iss` (Inno Setup) with an
  optional ONNX-weights component; `iscc` is Windows-only and not in CI.

**Env gotcha hit during 2.2:** killing python/uv mid-operation can leave
`onnxruntime-*.dist-info` without its package dir, so `uv sync` thinks it's
installed and the build omits it. Fix: `uv pip install --reinstall onnxruntime`;
always confirm `import onnxruntime` before a build. (Also: a `uv sync` wipes the
ad-hoc PyInstaller; build.ps1 reinstalls it via `uv pip`.)

---

### Gates known in advance (from the master plan)

These are expected and will be filled in with concrete artifacts/instructions
as the run reaches them:

- **🚦 Code-signing certs (M5b.1 / 5b.3)** - Windows EV cert (~$300-600/yr) and
  Apple Developer cert ($99/yr). The signing *step* will be wired into the build;
  the owner must obtain the certs. Investigate SignPath.io's free OSS program for
  Windows first.
  **STATUS - Windows signing step WIRED (TASK 5b.1), awaiting cert:**
  `installer/build.ps1 -Sign` now Authenticode-signs both the bundle exe and the
  installer via `signtool` (SHA-256 + RFC3161 timestamp). Cert comes from env
  (`SVCS_SIGN_CERT`+`SVCS_SIGN_PASSWORD`, or `SVCS_SIGN_THUMBPRINT`) so no secret
  is in the repo; with `-Sign` but no cert it warns and skips (unsigned beta still
  builds). The autonomous run could NOT execute signing (no cert). **Owner action:**
  obtain a cert (try SignPath.io's free OSS program first), set the env vars, and
  run `pwsh installer/build.ps1 -Installer -Sign` for the GA build.
- **🚦 Publishing a public release / tagging a beta (TASK 5.4, 5b.*)** - the agent
  prepares the installer, checksums, release checklist, and draft notes; the
  **owner** tags and publishes the GitHub Release.
  **STATUS - prep complete, awaiting owner (TASK 5.4):** `docs/RELEASE-CHECKLIST.md`
  (repeatable build → verify → checksums → draft) and `docs/release-notes-v2.0.0-beta.md`
  (draft notes) are written. The remaining steps are the owner's and were NOT done
  by the autonomous run (gated): build the installer (`installer/build.ps1 -Installer`)
  on a release machine, generate `SHA256SUMS.txt`, create the **`v2.1.0-beta`** tag,
  and publish the **pre-release** with the unsigned-beta warning. Nothing here is
  blocked on code - only on the human publish action.
- **Linux AppImage (5b.2) - built + smoke-tested in CI, not on the Windows host.**
  Not a gate: `installer/build.sh` + `installer/appimage/` (AppRun/desktop/icon)
  + `.github/workflows/appimage.yml` build a self-contained AppImage on
  `ubuntu-latest` (relocatable CPython + slim ONNX deps + static FFmpeg + model)
  and smoke-test it (launch → probe the dashboard). The autonomous run is on
  Windows, so it could not execute/verify the AppImage locally - that runs on the
  Linux CI runner. Scripts are `bash -n`-clean and pinned to LF. **Owner/CI
  action:** confirm the `AppImage` workflow goes green, then attach the artifact
  to the published Release (publishing itself is the gated step above).

- **🚦 macOS .dmg notarization (5b.3)** - needs the Apple cert; deferred unless the
  owner provides it. Linux AppImage (5b.2) is done first (no cert needed).
- **🚦 Rust encoder spike (M6)** - explicitly out of scope for this run; needs the
  owner's go-ahead. Skipped entirely.

- **R5 TASK 5.2 - background-reference compression: the QP half of the thesis is
  refuted by measurement; the win belongs to TASK 5.3.** Not a gate, and no code
  was shipped for the mode. TASK 5.2 proposed three mechanisms; each was measured
  on libx264 against both a clean synthetic static clip and a realistic one with
  per-frame sensor noise:
  1. *"raise the quantizer hard on background-only regions"* - **saturated.** File
     size is essentially FLAT above qoffset ~0.30 while VMAF falls steeply. On the
     noisy clip: qoffset 0.30 -> 759,847 B @ VMAF 95.65; qoffset 0.80 -> 780,159 B
     @ VMAF 67.23 (BIGGER, and 28 VMAF points worse). R4's existing ROI already
     sits at qoffset 0.43 by default, past the knee. There are no bits left to
     reclaim here.
  2. *"force a periodic clean background keyframe to act as a long-term reference"*
     - **already done, better, by the codec.** x264's mb-tree propagates bits to
     heavily-referenced blocks automatically. Every manual lever measured a wash or
     a regression: `-i_qfactor 2.0` -> 21,653 B @ 96.43 vs baseline 21,622 B @ 96.79;
     `-refs 8` -> 21,810 B @ 96.79; `-refs 16 -i_qfactor 2.0` -> 22,055 B @ 96.43.
  3. *"let subsequent frames delta against it (conditional-replenishment style)"* -
     **already implicit** in inter-frame skip coding; nothing to add at the ffmpeg
     layer. An explicit injected long-term reference would need H.264 LTR control
     that libx264 exposes no API for (NVENC does, but that is hardware-gated).
  There is also a structural argument that needs no measurement: the proposed mode
  differed from R4 ROI only by widening the qoffset clamp (0.6 -> 0.8), so for every
  qoffset <= 0.6 the two emit **byte-identical** output. It could only ever differ in
  the 0.6-0.8 band, which the data above shows is strictly worse. It therefore cannot
  satisfy its own acceptance ("smaller than the R4 ROI mode at equal measured VMAF").
  **What actually wins on static cameras is keyframe frequency**, which is TASK 5.3's
  stated scope ("extending the GOP through genuinely static stretches"): on the same
  static clip at fixed CRF 23, `-g 15` -> 37,578 B @ VMAF 96.80 vs `-g 150` -> 11,000 B
  @ VMAF 96.83, i.e. **70% smaller at equal VMAF**. **Resolution:** 5.2 ships only the
  piece that is real and that 5.3 requires - the static-scene measurement derived from
  the existing foreground signal (`background_motion_score` / `scene_is_static()`),
  which 5.3's risk note explicitly calls for ("drive this from the same foreground
  signal 5.2 uses"). No user-facing "background reference" toggle was shipped, because
  a control that trades 28 VMAF points for 0 bytes would mislead users.

- **R5 TASK 5.3 - adaptive GOP driven by the motion signal is refuted; the
  scene-change half already worked.** Not a gate. TASK 5.3 asked for two things.

  **(a) Scene-change keyframes: ALREADY WORKING, now guarded.** x264's built-in
  scene detection places an IDR at a hard cut, and `_build_output_kwargs` passes
  only `-g`, leaving `sc_threshold` at its default. Verified with ffprobe: at the
  production argv shape (`-g 500`, gop_seconds=20 at 25fps) a synthetic 4s cut
  gets an I-frame at exactly 4.0s. No new code was needed. What was missing was
  a guard, because `-sc_threshold 0` silently disables it and that flag already
  exists in `src/surveillance/server/services/hls_runner.py`, where it is CORRECT (HLS wants
  evenly sized segments). Copying the HLS argv into the recording encoder would
  degrade every recording with no error. `tests/engine/test_scene_change_keyframes.py`
  now pins this, including a negative control proving the test can fail.

  **(b) Content-adaptive GOP from the TASK 5.2 motion signal: REFUTED.** The R5
  plan says to drive this from "the same foreground signal 5.2 uses". Measured
  on 7 real CDnet surveillance clips (baseline, cameraJitter, dynamicBackground,
  intermittentObjectMotion, badWeather), sweeping GOP over 30/60/150/300/600 at
  CRF 23 with VMAF per point, and scoring motion with the same
  `BackgroundSubtractor` the pipeline uses:

      clip                     motion   saturation GOP
      baseline_office          0.0000        60
      baseline_pedestrians     0.0000       300
      baseline_highway         0.1580       300
      jitter_boulevard         0.0600       150
      dynamicBg_fountain01     0.0394        30
      intermittent_parking     0.0000        30
      badWeather_snowFall      0.0016        30

  The headline Pearson r was +0.556, which looks supportive and is not:
    * **Leave-one-out:** removing `baseline_highway` collapses r to **+0.009**.
      A single clip carries the entire correlation.
    * **Tied predictor:** motion = 0.0000 occurs three times, with saturation
      GOPs of 60, 300 and 30. A **10x spread on identical predictor input.**
    * **Permutation test:** p = 0.165 over 20,000 shuffles. Not significant.

  The mechanism explains it. The clips that punish a long GOP are the fountain
  and the snowfall: pixels churn constantly, but there is no coherent object
  motion, so the background subtractor scores them 0.0394 and 0.0016. The axis
  that actually moves the optimum is temporal entropy, and the available signal
  is blind to it. Seeing that axis needs a second detector, which the task's own
  risk note forbids ("do not double-count motion; drive this from the same
  foreground signal 5.2 uses"). **The task's constraint forecloses the only
  signal that would work.**

  Also worth recording: longer GOP monotonically trades bytes for VMAF on every
  clip tested, which is the same rate-distortion curve CRF already controls, and
  controls better. And the current default (gop_seconds=20) sits in the
  saturated region: on 5 of 6 clips, GOP 300 and 600 produced BYTE-IDENTICAL
  output. That is not harmful, but it means the default could be halved at
  roughly zero size cost and would double seek granularity for an operator
  scrubbing footage. **Left as an OWNER DECISION rather than changed here**,
  since it alters output for every existing user and the benefit is usability
  rather than compression.

  Correction worth carrying forward: an early probe suggested `-keyint_min == -g`
  suppressed cut keyframes. It does not. Re-measured at 25 and 30 fps across
  g=500 and g=600, the cut keyframe appeared every time (x264 also clamps
  min-keyint to keyint/2+1, so that setting never means what it reads like). The
  guard therefore asserts on `sc_threshold`, which reproduced reliably.

Authors: Bloodawn (KheivenD), 2026-06-02 (register), 2026-09-21 (current
gates), 2026-09-24 (merged).
