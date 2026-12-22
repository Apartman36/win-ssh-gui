FROM python:3.12-slim

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends openssh-client && rm -rf /var/lib/apt/lists/*
COPY . /app
RUN pip install --no-cache-dir --no-deps .

ENTRYPOINT ["win-ssh-gui-mcp"]