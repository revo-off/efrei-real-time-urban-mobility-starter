#!/bin/sh
# Étape « Publication » : pousse les images vers le registre (Docker Hub par défaut).
# Variables : IMAGE_PREFIX, IMAGE_TAG, DOCKER_USERNAME, DOCKER_TOKEN (jeton d'accès, jamais le mot de passe),
#             EXTRA_TAG (étiquette mobile, ex. nom de la branche), DOCKER_REGISTRY (vide = Docker Hub).
set -eu
cd "$(dirname "$0")/.."
: "${IMAGE_PREFIX:?}" "${IMAGE_TAG:?}" "${DOCKER_USERNAME:?}" "${DOCKER_TOKEN:?}"

# Le jeton passe par l'entrée standard : il n'apparaît ni dans la ligne de commande ni dans les logs.
printf '%s' "$DOCKER_TOKEN" | docker login ${DOCKER_REGISTRY:-} -u "$DOCKER_USERNAME" --password-stdin
trap 'docker logout ${DOCKER_REGISTRY:-} >/dev/null 2>&1 || true' EXIT

for service in pipeline backend frontend; do
  image="$IMAGE_PREFIX/urban-mobility-$service"
  if [ -n "${EXTRA_TAG:-}" ]; then
    docker tag "$image:$IMAGE_TAG" "$image:$EXTRA_TAG"
  fi
  echo ">> Push $image:$IMAGE_TAG"
  docker push -q "$image:$IMAGE_TAG"
  if [ -n "${EXTRA_TAG:-}" ]; then
    docker push -q "$image:$EXTRA_TAG"
  fi
done
