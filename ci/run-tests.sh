#!/bin/sh
# Lance ci/test.sh dans un conteneur python:3.11 (même version que les images applicatives).
# Nécessite : docker, git. Utilisable à l'identique en local et dans Jenkins.
set -eu
export MSYS_NO_PATHCONV=1   # Git Bash (Windows) : ne pas réécrire les chemins du conteneur
cd "$(dirname "$0")/.."

COMMIT=$(git rev-parse --short HEAD)
rm -rf reports && mkdir -p reports
echo ">> Tests et couverture sur le commit $COMMIT"
docker run --rm \
  -e COMMIT="$COMMIT" -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" \
  -v "$PWD":/app -w /app python:3.11-slim sh ci/test.sh
