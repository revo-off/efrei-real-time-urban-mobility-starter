#!/bin/sh
# Lance ci/test.sh : dans un conteneur python:3.11 (local), ou directement (CI_NATIVE=1, conteneur Jenkins).
# Pourquoi deux modes : avec un Jenkins lui-même dans Docker, monter l'espace de travail dans un conteneur
# frère est impossible (le chemin n'existe pas côté hôte) ; l'image Jenkins embarque donc Python et .venv.
set -eu
export MSYS_NO_PATHCONV=1   # Git Bash (Windows) : ne pas réécrire les chemins du conteneur
cd "$(dirname "$0")/.."

COMMIT=$(git rev-parse --short HEAD)
rm -rf reports && mkdir -p reports
echo ">> Tests et couverture sur le commit $COMMIT"
if [ "${CI_NATIVE:-0}" = "1" ]; then
  COMMIT="$COMMIT" PATH="$PWD/.venv/bin:$PATH" sh ci/test.sh
  exit $?
fi
docker run --rm \
  -e COMMIT="$COMMIT" -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" \
  -v "$PWD":/app -w /app python:3.11-slim sh ci/test.sh
