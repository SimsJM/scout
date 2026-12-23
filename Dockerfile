# Both images are pinned by digest, so a changed tag can't change what you build.
FROM ghcr.io/astral-sh/uv:0.13.9@sha256:d3b601f0c7b118bc1753febf7c41cc80981df678445e0254284eecf84db79a7d AS uv
FROM python:3.13-slim-trixie@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534

COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 PYTHONUNBUFFERED=1

# The code belongs to root, so Scout can't change itself.
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
# Without libegl1 the browser has no WebGL, and some shops turn it away.
RUN .venv/bin/python -m playwright install-deps firefox \
 && apt-get install -y --no-install-recommends libegl1 && rm -rf /var/lib/apt/lists/*
# Data the browser library keeps in its own package folder, so root has to fetch it.
RUN .venv/bin/python -c "from camoucore.fpgen_model import ensure_fpgen_model as get; get()"
RUN useradd --create-home --uid 1000 scout && mkdir /data && chown scout /data

# The browser goes in the home folder of the user that runs it.
USER scout
RUN /app/.venv/bin/python -m camoucat set official/stable/159.0-beta.48 \
 && /app/.venv/bin/python -m camoucat fetch

# Last, so that an update to Scout doesn't download the browser again.
USER root
COPY README.md LICENSE ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable
USER scout

# Settings, certificate and sites.json live in /data.
WORKDIR /data
EXPOSE 8443
ENTRYPOINT ["/app/.venv/bin/python", "-m", "scout"]
