#!/bin/sh
# Étape « Vérification » : contrôle l'état des workloads et l'accessibilité des services après déploiement.
# Échoue (code 1) si un workload n'est pas prêt, si la version déployée n'est pas celle attendue,
# ou si un service ne répond pas. En cas d'échec, affiche des diagnostics.
set -eu
cd "$(dirname "$0")/.."
: "${IMAGE_PREFIX:?}" "${IMAGE_TAG:?}"
NS=urban-mobility
K="kubectl -n $NS"

diagnostics() {
  echo "---- DIAGNOSTIC ----" >&2
  $K get pods -o wide >&2 || true
  $K describe pods 2>/dev/null | grep -E "^(Name:|  Warning|Events:)" -A3 | tail -n 60 >&2 || true
  for d in backend frontend pipeline; do
    echo "-- logs $d" >&2; $K logs "deploy/$d" --tail=20 >&2 || true
  done
}
trap 'rc=$?; [ $rc -ne 0 ] && diagnostics; exit $rc' EXIT

echo ">> Bases de données"
$K rollout status statefulset/postgres --timeout=300s
$K rollout status statefulset/cassandra --timeout=900s   # 3 nœuds démarrés un par un

echo ">> Applications"
for d in backend frontend pipeline; do
  $K rollout status "deployment/$d" --timeout=300s
done

echo ">> Version déployée = version validée (${IMAGE_TAG})"
for d in backend frontend pipeline; do
  image=$($K get "deployment/$d" -o jsonpath='{.spec.template.spec.containers[0].image}')
  expected="$IMAGE_PREFIX/urban-mobility-$d:$IMAGE_TAG"
  [ "$image" = "$expected" ] || { echo "ERREUR : $d exécute $image, attendu $expected" >&2; exit 1; }
  echo "   $d -> $image"
done

echo ">> Accessibilité (requêtes émises depuis le cluster, via les Services)"
probe='import sys,urllib.request; r=urllib.request.urlopen(sys.argv[1],timeout=15); print(r.status, r.read(200).decode()[:120]); sys.exit(0 if r.status==200 else 1)'
$K exec deploy/backend -- python -c "$probe" http://backend:8000/api/health/live
$K exec deploy/backend -- python -c "$probe" http://frontend:8501/_stcore/health
# /api/health : 200 = PostgreSQL joignable (statut ok ou degraded) ; 503 = base indisponible.
$K exec deploy/backend -- python -c "$probe" http://backend:8000/api/health

echo ">> Résumé"
$K get pods,svc
echo "Déploiement vérifié : $IMAGE_TAG"
