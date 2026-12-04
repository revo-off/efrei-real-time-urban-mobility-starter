#!/bin/sh
# Étape « Préparation » : vérifie les outils et installe les dépendances Python dans .venv (Python 3.11).
# Utilisé par Jenkins (CI_NATIVE=1 : les tests tournent dans le conteneur Jenkins, voir jenkins/Dockerfile).
set -eu
cd "$(dirname "$0")/.."

echo ">> Outils disponibles"
for tool in git uv docker kubectl envsubst sonar-scanner; do
  if command -v "$tool" >/dev/null 2>&1; then
    printf '   %-14s OK\n' "$tool"
  else
    printf '   %-14s ABSENT\n' "$tool"
    missing="${missing:-} $tool"
  fi
done
if [ -n "${missing:-}" ]; then
  echo "ERREUR : outils manquants :$missing" >&2
  exit 1
fi
uv --version
docker --version
kubectl version --client 2>/dev/null | head -n1 || true

echo ">> Environnement Python (.venv)"
# Python 3.11 = version des images Docker : les tests portent sur l'environnement réellement déployé.
rm -rf .venv
uv venv --python 3.11 .venv
uv pip install -q --python .venv/bin/python \
  -r requirements.txt -r data_pipeline/requirements.txt \
  -r backend/requirements.txt -r frontend/requirements-python.txt
.venv/bin/python --version
uv pip list --python .venv/bin/python 2>/dev/null | grep -iE '^(pytest|fastapi|streamlit|pandas) ' || true
