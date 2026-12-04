#!/bin/sh
# Étape « Déploiement » : déploie la version IMAGE_TAG sur le cluster pointé par KUBECONFIG.
# Variables : KUBECONFIG, IMAGE_PREFIX, IMAGE_TAG, POSTGRES_PASSWORD (créé en Secret, jamais écrit sur disque).
set -eu
cd "$(dirname "$0")/.."
: "${IMAGE_PREFIX:?}" "${IMAGE_TAG:?}" "${POSTGRES_PASSWORD:?}"
NS=urban-mobility

echo ">> Cluster cible"
kubectl cluster-info | head -n1
kubectl get nodes

echo ">> Namespace, Secret et ConfigMap d'initialisation SQL"
kubectl apply -f k8s/namespace.yaml
# --dry-run + apply : crée ou met à jour sans échouer si l'objet existe déjà (idempotent).
kubectl -n "$NS" create secret generic app-secrets \
  --from-literal=POSTGRES_PASSWORD="$POSTGRES_PASSWORD" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" create configmap postgres-init \
  --from-file=init.sql=database/postgres/init.sql --dry-run=client -o yaml | kubectl apply -f -

echo ">> Application des manifests (images ${IMAGE_PREFIX}/urban-mobility-*:${IMAGE_TAG})"
# Seules ces deux variables sont substituées : ${POD_IP} (sondes Cassandra) reste intact.
kubectl kustomize k8s | envsubst '${IMAGE_PREFIX} ${IMAGE_TAG}' | kubectl apply -f -
