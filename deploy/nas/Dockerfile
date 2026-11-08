# Image du NAS : tableau de bord (lecture seule) et réception des trajets de la carte. Aucun accès au bus.
# Depuis la racine du dépôt : docker build -f deploy/nas/Dockerfile -t dcipher:<version> .
FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml definitions.yaml ./
COPY src ./src
# COPY garde les droits des sources (660 sur le NAS) : sans ce chmod, l'utilisateur 568 ne lit pas definitions.yaml.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg mesa-va-drivers libcairo2 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir '.[video]' && dcipher --version && python -c "import cairocffi" && chmod -R a+rX /app
# Utilisateur « apps » de TrueNAS : propriétaire du dataset, sans compte dans l'image.
USER 568:568
# Défaut : tableau de bord. Le service de réception remplace la commande (compose.yaml).
CMD ["dcipher", "dash", "--defs", "/app/definitions.yaml", "--out", "/data/sessions", "--host", "0.0.0.0"]
