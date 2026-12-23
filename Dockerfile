FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends openssh-client && rm -rf /var/lib/apt/lists/*
COPY . /app
RUN pip install --no-cache-dir --require-hashes -r .github/requirements-docker.txt \
    && pip install --no-cache-dir --no-deps --no-build-isolation -e . \
    && useradd --create-home --shell /bin/sh appuser \
    && chown -R appuser:appuser /app

USER appuser
ENTRYPOINT ["win-ssh-gui-mcp"]
