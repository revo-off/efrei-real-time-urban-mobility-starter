#!/bin/sh
# Génère le kubeconfig que Jenkins utilisera pour le « déploiement distant » sur Minikube,
# et l'enregistre en base64 dans .env (KUBECONFIG_B64, fichier ignoré par Git).
#
# Le conteneur Jenkins n'atteint pas 127.0.0.1 de l'hôte : on remplace l'adresse du serveur par l'IP de
# Minikube sur son réseau Docker (le certificat de l'API la couvre). Jenkins doit donc rejoindre ce réseau :
#   docker compose -f docker-compose.jenkins.yml -f docker-compose.jenkins.minikube.yml up -d
set -eu
cd "$(dirname "$0")/.."

IP=$(minikube ip)
RAW=$(kubectl config view --raw --flatten --minify --context=minikube)
CONFIG=$(printf '%s\n' "$RAW" | sed "s#server: .*#server: https://${IP}:8443#")
B64=$(printf '%s\n' "$CONFIG" | base64 | tr -d '\n')

touch .env
grep -v '^KUBECONFIG_B64=' .env > .env.tmp || true
printf 'KUBECONFIG_B64=%s\n' "$B64" >> .env.tmp
mv .env.tmp .env
echo "kubeconfig (serveur https://${IP}:8443) enregistré dans .env"
