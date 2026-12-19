#!/usr/bin/env bash
#
# installer/build.sh - build a Linux AppImage for SVCS (M5b TASK 5b.2).
#
# Produces a single self-contained dist/SVCS-<arch>.AppImage that runs the
# dashboard on a clean Ubuntu with no Python, FFmpeg, or pip required: it bundles
# a relocatable standalone CPython (via uv), the project on the slim ONNX
# detection path (core deps only, no heavy ML extras), the yolov8n.onnx model,
# and a static FFmpeg.
#
# Linux-only (uses appimagetool). Run on Ubuntu or in the appimage CI job.
#
#   ./installer/build.sh
#
# Author: Bloodawn (KheivenD), 2026-06-03 (TASK 5b.2 - Linux AppImage).
set -euo pipefail

HERE="$(cd "$(dirname "${0}")/.." && pwd)"   # repo root
ARCH="${ARCH:-x86_64}"
PYVER="${PYVER:-3.11}"
APPDIR="${HERE}/dist/SVCS.AppDir"
OUT="${HERE}/dist/SVCS-${ARCH}.AppImage"

# Pinned third-party downloads. Each one is checked against its SHA-256 before
# use; bump the URL and the hash together. FFmpeg comes from a BtbN month-end
# autobuild (kept for two years) on the 8.1 release branch; the hashes match the
# checksums.sha256 published with that release.
FFMPEG_TAG="autobuild-2026-11-30-12-45"
FFMPEG_BUILD="ffmpeg-n8.1.3-1018-g945159fc5b"
case "${ARCH}" in
    x86_64)
        FFMPEG_ASSET="${FFMPEG_BUILD}-linux64-gpl-8.1.tar.xz"
        FFMPEG_SHA256="3bd3f0fbc19de29dc1ab395ca8539cd4f202d6a95be6a7ff7a8e2ddb966f92da"
        APPIMAGETOOL_SHA256="b90f4a8b18967545fda78a445b27680a1642f1ef9488ced28b65398f2be7add2" ;;
    aarch64)
        FFMPEG_ASSET="${FFMPEG_BUILD}-linuxarm64-gpl-8.1.tar.xz"
        FFMPEG_SHA256="ecc3b94e08441bbb1d1ed4e1d27c6000d8f8e7069a74661db639b8228fce6fdd"
        APPIMAGETOOL_SHA256="a48972e5ae91c944c5a7c80214e7e0a42dd6aa3ae979d8756203512a74ff574d" ;;
    *) echo "ERROR: unsupported ARCH ${ARCH} (x86_64 or aarch64)"; exit 1 ;;
esac
FFMPEG_URL="https://github.com/BtbN/FFmpeg-Builds/releases/download/${FFMPEG_TAG}/${FFMPEG_ASSET}"
# AppImageKit is archived, so its "continuous" release no longer changes.
APPIMAGETOOL_URL="https://github.com/AppImage/AppImageKit/releases/download/continuous/appimagetool-${ARCH}.AppImage"

# Private scratch folder: fixed names in /tmp could be planted by another user.
WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT

# fetch_verified URL DEST SHA256: download, then refuse anything but the pinned file.
fetch_verified() {
    curl -fsSL "$1" -o "$2"
    local got
    got="$(sha256sum "$2" | cut -d' ' -f1)"
    if [ "${got}" != "$3" ]; then
        echo "ERROR: $(basename "$2") SHA-256 ${got} does not match the pinned $3"
        rm -f "$2"
        exit 1
    fi
}

echo "==> Building SVCS AppImage (arch=${ARCH}, python=${PYVER})"

command -v uv >/dev/null 2>&1 || { echo "ERROR: uv is required (https://astral.sh/uv)"; exit 1; }
command -v curl >/dev/null 2>&1 || { echo "ERROR: curl is required"; exit 1; }

rm -rf "${APPDIR}"
mkdir -p "${APPDIR}/usr/bin" "${APPDIR}/usr/share/svcs" \
         "${APPDIR}/usr/share/applications" \
         "${APPDIR}/usr/share/icons/hicolor/256x256/apps"

# 1. Relocatable standalone CPython (uv's managed pythons are relocatable).
echo "==> [1/6] Bundling standalone Python ${PYVER}"
uv python install "${PYVER}"
SRC_PY="$(uv python find "${PYVER}")"            # .../install/bin/python3
SRC_PY_ROOT="$(dirname "$(dirname "${SRC_PY}")")"
cp -a "${SRC_PY_ROOT}" "${APPDIR}/usr/python"

# 2. Virtualenv with the project + core ONNX deps (no heavy ML extras).
echo "==> [2/6] Installing project (slim ONNX path)"
"${APPDIR}/usr/python/bin/python3" -m venv "${APPDIR}/usr/venv"
"${APPDIR}/usr/venv/bin/python" -m pip install --upgrade pip >/dev/null
"${APPDIR}/usr/venv/bin/python" -m pip install "${HERE}"

# 3. App source + entry point + detection model.
echo "==> [3/6] Staging app + model"
cp "${HERE}/run_gui.py" "${APPDIR}/usr/share/svcs/run_gui.py"
cp -r "${HERE}/src" "${APPDIR}/usr/share/svcs/src"
cp "${HERE}/yolov8n.onnx" "${APPDIR}/usr/share/svcs/yolov8n.onnx"

# 4. Static FFmpeg (LGPL/GPL static build, on PATH inside the AppImage).
echo "==> [4/6] Bundling static FFmpeg"
fetch_verified "${FFMPEG_URL}" "${WORK}/ffmpeg.tar.xz" "${FFMPEG_SHA256}"
mkdir -p "${WORK}/ffmpeg" && tar -xf "${WORK}/ffmpeg.tar.xz" -C "${WORK}/ffmpeg" --strip-components=1
cp "${WORK}/ffmpeg/bin/ffmpeg" "${WORK}/ffmpeg/bin/ffprobe" "${APPDIR}/usr/bin/"
cp "${WORK}/ffmpeg/LICENSE.txt" "${APPDIR}/usr/share/svcs/FFMPEG-LICENSE.txt"

# 5. AppRun, desktop entry, icon.
echo "==> [5/6] Adding AppRun + desktop + icon"
cp "${HERE}/installer/appimage/AppRun" "${APPDIR}/AppRun"
chmod +x "${APPDIR}/AppRun"
cp "${HERE}/installer/appimage/svcs.desktop" "${APPDIR}/svcs.desktop"
cp "${HERE}/installer/appimage/svcs.desktop" "${APPDIR}/usr/share/applications/svcs.desktop"
# A minimal placeholder icon (replace with real branding before GA). 1x1 PNG.
ICON_B64="iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M8AAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
echo "${ICON_B64}" | base64 -d > "${APPDIR}/svcs.png"
cp "${APPDIR}/svcs.png" "${APPDIR}/usr/share/icons/hicolor/256x256/apps/svcs.png"
cp "${APPDIR}/svcs.png" "${APPDIR}/.DirIcon"

# 6. Package with appimagetool.
echo "==> [6/6] Packaging with appimagetool"
TOOL="${WORK}/appimagetool-${ARCH}.AppImage"
fetch_verified "${APPIMAGETOOL_URL}" "${TOOL}" "${APPIMAGETOOL_SHA256}"
chmod +x "${TOOL}"
# --appimage-extract-and-run lets appimagetool run without FUSE (CI has no FUSE).
ARCH="${ARCH}" "${TOOL}" --appimage-extract-and-run "${APPDIR}" "${OUT}"

echo "==> Built: ${OUT}"
ls -lh "${OUT}"
