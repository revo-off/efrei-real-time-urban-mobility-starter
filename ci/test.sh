#!/bin/sh
# Tests + couverture. S'exécute DANS un environnement Python 3.11 (voir ci/run-tests.sh).
# Produit : reports/junit.xml, reports/coverage.xml (Sonar), reports/htmlcov/ (lisible), reports/commit.txt
set -eu
cd "$(dirname "$0")/.."
export PYTHONDONTWRITEBYTECODE=1 COVERAGE_FILE=reports/.coverage
mkdir -p reports

# Dépendances : déjà installées par ci/prepare.sh (Jenkins, .venv) ; sinon installées ici (conteneur local).
if [ "${CI_NATIVE:-0}" != "1" ]; then
  pip install -q --disable-pip-version-check \
    -r requirements.txt -r data_pipeline/requirements.txt \
    -r backend/requirements.txt -r frontend/requirements-python.txt
fi

status=0
# fail_under = 80 (.coveragerc) : le build échoue sous 80 % de couverture.
python -m pytest -p no:cacheprovider --cov \
  --cov-report=term-missing:skip-covered \
  --cov-report=xml:reports/coverage.xml \
  --cov-report=html:reports/htmlcov \
  --junitxml=reports/junit.xml || status=$?

# Commit testé : vérifié avant l'analyse Sonar pour garantir que le rapport correspond au code analysé.
echo "${COMMIT:-unknown}" > reports/commit.txt
# Rend les rapports à l'utilisateur de l'hôte (le conteneur tourne en root).
if [ -n "${HOST_UID:-}" ]; then chown -R "$HOST_UID:${HOST_GID:-$HOST_UID}" reports || true; fi
exit $status
