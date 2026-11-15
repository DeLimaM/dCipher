# NAS image: dashboard (read-only) and reception of the board's trips. No bus access.
# From the repository root: docker build -f deploy/nas/Dockerfile -t dcipher:<version> .
FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml definitions.yaml ./
COPY src ./src
# COPY keeps the source permissions (660 on the NAS): without this chmod, user 568 cannot read definitions.yaml.
RUN pip install --no-cache-dir . && dcipher --version && chmod -R a+rX /app
# TrueNAS "apps" user: owner of the dataset, without an account in the image.
USER 568:568
# Default: dashboard. The reception service replaces the command (compose.yaml).
CMD ["dcipher", "dash", "--defs", "/app/definitions.yaml", "--out", "/data/sessions", "--host", "0.0.0.0"]
