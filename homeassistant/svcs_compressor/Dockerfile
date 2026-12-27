FROM python:3.11-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libgl1 libglib2.0-0 curl \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir uv==0.11.7

# The app is fetched at a pinned commit because a Home Assistant add-on can only
# copy files from its own folder.
ARG SVCS_REF=e3e53370147214b56d25acaab90cdc4b753f05e3
ENV UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv PYTHONUNBUFFERED=1
WORKDIR /app
RUN curl -fsSL "https://github.com/Blood-Dawn/Video-compression_2026/archive/${SVCS_REF}.tar.gz" \
        | tar xz --strip-components=1 \
    && uv sync --frozen --no-dev

COPY frigate_archive.py /app/frigate_archive.py

ARG BUILD_VERSION=dev
ARG BUILD_ARCH=amd64
LABEL io.hass.version="${BUILD_VERSION}" io.hass.type="app" io.hass.arch="${BUILD_ARCH}"
CMD ["/app/.venv/bin/python", "/app/frigate_archive.py"]
