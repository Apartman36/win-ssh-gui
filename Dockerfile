FROM python:3.15-slim

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends openssh-client && rm -rf /var/lib/apt/lists/*
COPY . /app
RUN pip install --no-cache-dir --no-deps . \
    && useradd --create-home --shell /bin/sh appuser \
    && chown -R appuser:appuser /app

USER appuser
ENTRYPOINT ["win-ssh-gui-mcp"]
