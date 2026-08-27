FROM python:3.12.3-slim-bookworm

# Build-time proxy args (empty by default; set via `docker compose build --build-arg`),
# converted to ENV so pip / poetry / playwright can reach the network through the proxy.
ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY
ENV HTTP_PROXY=${HTTP_PROXY} \
    HTTPS_PROXY=${HTTPS_PROXY} \
    NO_PROXY=${NO_PROXY}

# pypi.org is unreachable/hangs from this network, so install everything from
# the Tsinghua PyPI mirror instead. Pick a different mirror if this one fails.
ENV PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
    PIP_TRUSTED_HOST=pypi.tuna.tsinghua.edu.cn \
    POETRY_VERSION=1.8.0

# Install system dependencies from the Tsinghua PyPI mirror
RUN pip install "poetry==$POETRY_VERSION"

# Set work directory
WORKDIR /app

# Copy only requirements to cache them in docker layer
COPY poetry.lock pyproject.toml /app/

# Disable the creation of virtual environments
RUN poetry config virtualenvs.create false

# Note: we do NOT run `poetry source add` here — it rewrites pyproject.toml
# and breaks the poetry.lock content-hash match. Poetry 1.8 falls back to the
# default PyPI index, which is overridden above via PIP_INDEX_URL, so
# `poetry install` already pulls from the mirror using the committed lock.

# Install dependencies (uses PIP_INDEX_URL mirror above)
RUN poetry install

# --- Optional: screenshot-preview Chromium ---
# `playwright install --with-deps` runs apt-get (Debian), which hangs on this
# network, and downloads the Chromium browser from a CDN. Both need a mirror,
# and deb.debian.org is unreachable here. Point apt at the Tsinghua Debian
# mirror and Playwright's browser download at a CDN mirror, then retry once.
# Screenshot preview is OPTIONAL: if Chromium still can't be installed, disable
# it so the build still succeeds (the app probes and simply skips the feature).
ENV PLAYWRIGHT_DOWNLOAD_CONNECTION_TIMEOUT=120000 \
    PLAYWRIGHT_BROWSERS_PATH=0
RUN if sed -i 's|deb.debian.org|mirrors.tuna.tsinghua.edu.cn/debian|g' /etc/apt/sources.list.d/debian.sources 2>/dev/null; then \
      echo "apt: patched debian.sources"; \
    else \
      sed -i 's|deb.debian.org|mirrors.tuna.tsinghua.edu.cn/debian|g' /etc/apt/sources.list 2>/dev/null || true; \
      echo "apt: patched sources.list"; \
    fi; \
    if apt-get update && playwright install --with-deps chromium; then \
      echo "OK: screenshot-preview Chromium installed"; \
    else \
      echo "WARN: screenshot-preview Chromium NOT installed; app will run without it"; \
    fi

# ffmpeg is required by moviepy to decode video payloads (DeepSeek vision
# fallback extracts JPEG frames from uploads). The earlier source mirroring
# produced broken URLs (e.g. /debian/debian), so rewrite the apt sources to the
# correct Tsinghua paths before installing.
RUN rm -f /etc/apt/sources.list.d/*.list /etc/apt/sources.list; \
    mkdir -p /etc/apt/sources.list.d; \
    printf 'Types: deb\nURIs: http://mirrors.tuna.tsinghua.edu.cn/debian\nSuites: bookworm bookworm-updates\nComponents: main\nSigned-By: /usr/share/keyrings/debian-archive-keyring.gpg\n\nTypes: deb\nURIs: http://mirrors.tuna.tsinghua.edu.cn/debian-security\nSuites: bookworm-security\nComponents: main\nSigned-By: /usr/share/keyrings/debian-archive-keyring.gpg\n' > /etc/apt/sources.list.d/debian.sources; \
    apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*

# Copy the current directory contents into the container at /app
COPY ./ /app/
