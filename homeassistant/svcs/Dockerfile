# SVCS as a Home Assistant app. The build context is this folder, so the source
# is fetched from GitHub rather than copied.
FROM python:3.11-slim-bookworm

ARG SVCS_REF=main
ARG BUILD_VERSION=dev
ARG BUILD_ARCH=amd64

LABEL io.hass.version="${BUILD_VERSION}" io.hass.type="app" io.hass.arch="${BUILD_ARCH}"

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libgl1 libglib2.0-0 curl ca-certificates \
    && apt-get clean \
    && pip install --no-cache-dir uv==0.11.7

WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv PYTHONUNBUFFERED=1

RUN curl -fsSL "https://github.com/Blood-Dawn/Video-compression_2026/archive/${SVCS_REF}.tar.gz" \
    | tar -xz --strip-components=1 \
        --wildcards --no-wildcards-match-slash \
        '*/pyproject.toml' '*/uv.lock' '*/README.md' '*/run_gui.py' '*/yolov8n.onnx' '*/src' \
    && uv sync --frozen --no-dev --no-install-project

COPY run.py /run.py

# State (password session, search models, settings) lives in /data, which
# Home Assistant keeps across updates.
ENV XDG_DATA_HOME=/data/state XDG_CONFIG_HOME=/data/state/config XDG_CACHE_HOME=/data/state/cache

EXPOSE 5000
CMD ["/app/.venv/bin/python", "/run.py"]
