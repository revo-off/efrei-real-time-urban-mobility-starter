#!/bin/sh
# Étape « Build Docker » : construit les 3 images (pipeline, backend, frontend) pour le commit courant.
# Variables : IMAGE_PREFIX (ex. utilisateur Docker Hub ou registre/namespace), IMAGE_TAG (ex. hash du commit).
set -eu
cd "$(dirname "$0")/.."
: "${IMAGE_PREFIX:?IMAGE_PREFIX manquant}" "${IMAGE_TAG:?IMAGE_TAG manquant}"

echo ">> Validation de la configuration Compose"
POSTGRES_PASSWORD=ci_placeholder docker compose -f docker-compose.yml config -q

for service in pipeline backend frontend; do
  # Le Dockerfile du pipeline est dans data_pipeline/ ; ceux des autres services portent leur nom.
  dockerfile="$service/Dockerfile"
  [ "$service" = "pipeline" ] && dockerfile="data_pipeline/Dockerfile"
  image="$IMAGE_PREFIX/urban-mobility-$service:$IMAGE_TAG"
  echo ">> Build $image"
  docker build -f "$dockerfile" -t "$image" \
    --label "org.opencontainers.image.revision=$IMAGE_TAG" .
done
docker images "$IMAGE_PREFIX/urban-mobility-*" --format '   {{.Repository}}:{{.Tag}}  {{.Size}}'
