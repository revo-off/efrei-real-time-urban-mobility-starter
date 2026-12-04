#!/bin/sh
# Analyse SonarQube du code testé par ci/run-tests.sh, puis attend le Quality Gate.
# Échoue (code de sortie 1) si le Quality Gate n'est pas respecté.
# Variables : SONAR_TOKEN (obligatoire, lue dans .env si absente),
#             SONAR_NETWORK (défaut urban-mobility-sonar), SONAR_SCAN_URL (défaut http://sonarqube:9000).
set -eu
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/.."

if [ -z "${SONAR_TOKEN:-}" ] && [ -f .env ]; then
  SONAR_TOKEN=$(grep -E '^SONAR_TOKEN=' .env | head -n1 | cut -d= -f2- | tr -d '\r') || true
  export SONAR_TOKEN
fi
: "${SONAR_TOKEN:?SONAR_TOKEN manquant : lancer python sonar/setup.py (voir docs/tests-sonarqube.md)}"

COMMIT=$(git rev-parse --short HEAD)
FULL_SHA=$(git rev-parse HEAD)
TESTED=$(cat reports/commit.txt 2>/dev/null | tr -d '\r' || echo none)
if [ "$TESTED" != "$COMMIT" ]; then
  echo "ERREUR : les rapports de couverture sont ceux du commit '$TESTED', pas '$COMMIT'." >&2
  echo "Relancer ci/run-tests.sh avant l'analyse." >&2
  exit 1
fi
if ! git diff --quiet HEAD; then
  echo "ATTENTION : des modifications non committées existent ; l'analyse porte sur le répertoire de travail." >&2
fi

echo ">> Analyse SonarQube du commit $COMMIT (attente du Quality Gate)"
if [ "${CI_NATIVE:-0}" = "1" ]; then
  # Scanner installé dans l'image Jenkins (voir jenkins/Dockerfile).
  SONAR_HOST_URL="${SONAR_SCAN_URL:-http://sonarqube:9000}" exec sonar-scanner     -Dsonar.projectVersion="$COMMIT" -Dsonar.scm.revision="$FULL_SHA"     -Dsonar.qualitygate.wait=true -Dsonar.qualitygate.timeout=300
fi
docker run --rm \
  --network "${SONAR_NETWORK:-urban-mobility-sonar}" \
  -e SONAR_HOST_URL="${SONAR_SCAN_URL:-http://sonarqube:9000}" \
  -e SONAR_TOKEN \
  -v "$PWD":/usr/src \
  sonarsource/sonar-scanner-cli \
  -Dsonar.projectVersion="$COMMIT" \
  -Dsonar.scm.revision="$FULL_SHA" \
  -Dsonar.qualitygate.wait=true \
  -Dsonar.qualitygate.timeout=300
