# 5.5 Jenkins : intégration et déploiement continus

Ce document explique le pipeline Jenkins (de l'archivage du code jusqu'à la vérification du déploiement sur Kubernetes), l'environnement qui l'exécute (Jenkins dans Docker), les manifests Kubernetes que le déploiement applique, et ce qui a été vérifié ou pas.

## 1. Vue d'ensemble

```
GitHub (fork, branche dev/main)
   │  clone (Jenkinsfile)
   ▼
Jenkins (conteneur) ── Checkout ─ Préparation ─ Tests ─ Analyse qualité ─ Build Docker ─ Publication ─ Déploiement ─ Vérification
   │                                              │            │                │             │             │
   │                                       reports/ (JUnit,   SonarQube      3 images       Docker Hub    kubectl ──> Minikube
   │                                       coverage, HTML)   Quality Gate                                  (kubeconfig distant)
   └── socket Docker de l'hôte (build, push)
```

| Étape du cahier des charges | Étape Jenkins | Script | Comportement |
|---|---|---|---|
| Checkout | `Checkout` | `checkout scm` | récupère le code du fork et de la branche ; l'étiquette d'image est le hash du commit |
| Préparation | `Préparation` | `ci/prepare.sh` | vérifie les outils (git, uv, docker, kubectl, envsubst, sonar-scanner), crée `.venv` en **Python 3.11** et installe les dépendances |
| Tests | `Tests` | `ci/run-tests.sh` | 175 tests + couverture ; publie `junit.xml` dans Jenkins et archive `reports/` (dont le rapport HTML) ; échoue sous 80 % |
| Analyse qualité | `Analyse qualité` | `ci/run-sonar.sh` | analyse SonarQube puis attend le Quality Gate ; **échoue s'il est rouge**, ce qui empêche toute étape suivante |
| Build Docker | `Build Docker` | `ci/build-images.sh` | valide `docker-compose.yml` et construit les images `pipeline`, `backend`, `frontend` |
| Publication | `Publication` | `ci/publish-images.sh` | pousse les images sur Docker Hub (étiquettes : hash du commit et nom de la branche) |
| Déploiement | `Déploiement` | `ci/deploy.sh` | applique les manifests sur le cluster distant avec **la version qui vient d'être validée** |
| Vérification | `Vérification` | `ci/verify-deploy.sh` | contrôle l'état des workloads, la version déployée et l'accessibilité des services |

**Un échec arrête le pipeline** : en pipeline déclaratif, une étape en erreur saute toutes les suivantes. Un test en échec, une couverture sous 80 % ou un Quality Gate rouge n'aboutissent donc jamais à une image publiée ni à un déploiement.

**Branches** : la publication, le déploiement et la vérification ne s'exécutent que sur `main` et `dev`, et seulement si le paramètre `DEPLOY` est vrai (valeur par défaut). L'étape `Publication` est ignorée si aucun jeton Docker Hub n'est configuré. Les autres branches passent donc par les tests, Sonar et le build, sans rien publier.

**Même code en local et dans Jenkins** : le `Jenkinsfile` ne contient que de l'orchestration ; chaque étape appelle un script de `ci/`. Ce que l'on lance à la main est exactement ce que Jenkins exécute, ce qui rend le pipeline testable sans Jenkins.

## 2. Jenkins dans Docker

| Fichier | Rôle |
|---|---|
| `docker-compose.jenkins.yml` | service Jenkins (port 8080), réseau de SonarQube |
| `docker-compose.jenkins.minikube.yml` | surcharge optionnelle : rejoint le réseau de Minikube |
| `jenkins/Dockerfile` | image Jenkins avec Docker CLI, kubectl, sonar-scanner, uv + Python 3.11 |
| `jenkins/plugins.txt` | plugins installés |
| `jenkins/casc.yaml` | configuration « as code » : utilisateur, credentials, job |

**Configuration entièrement reproductible** (plugin *Configuration as Code*) : au démarrage, Jenkins crée l'utilisateur `admin`, les credentials et le job `urban-mobility` (pipeline lu dans le `Jenkinsfile` du dépôt GitHub, branche `dev`, interrogation du dépôt toutes les 5 minutes). Aucune saisie dans l'interface n'est nécessaire.

**Les outils vivent dans l'image Jenkins**, car les tests, l'analyse et le déploiement s'y exécutent directement (`CI_NATIVE=1`). Avec un Jenkins lui-même dans Docker, lancer un conteneur frère qui monte l'espace de travail ne marche pas : le chemin n'existe pas côté hôte. Le démon Docker utilisé pour construire et pousser les images est celui de l'hôte (socket monté), sans « Docker dans Docker ».

**Python 3.11 dans l'image Jenkins.** La Debian de l'image Jenkins fournit Python 3.13, alors que les images applicatives utilisent 3.11. Pour tester l'environnement réellement déployé, l'image installe un interpréteur 3.11 isolé avec `uv`, et `ci/prepare.sh` crée `.venv` avec lui.

### Credentials Jenkins

Créés par `jenkins/casc.yaml` à partir des variables du fichier `.env` (ignoré par Git) :

| Credential | Type | Source (`.env`) | Utilisation |
|---|---|---|---|
| `dockerhub` | Utilisateur + mot de passe | `DOCKERHUB_USERNAME`, `DOCKERHUB_TOKEN` | publication ; le nom d'utilisateur sert aussi de préfixe aux images |
| `sonar-token` | Texte secret | `SONAR_TOKEN` | analyse SonarQube |
| `k8s-postgres-password` | Texte secret | `POSTGRES_PASSWORD` | devient le Secret Kubernetes `app-secrets` |
| `kubeconfig` | Fichier secret | `KUBECONFIG_B64` | accès au cluster distant |

Précautions :
- `DOCKERHUB_TOKEN` doit être un **jeton d'accès** (Docker Hub > Account settings > Personal access tokens), jamais le mot de passe du compte. Il est transmis à `docker login` par l'entrée standard et masqué dans les journaux (`DOCKER_TOKEN=****`).
- Le mot de passe PostgreSQL n'est écrit ni dans un manifest ni sur disque : `ci/deploy.sh` crée le Secret directement depuis la variable d'environnement.
- Le `kubeconfig` contient un certificat client qui donne les droits d'administration sur le cluster : le credential Jenkins doit rester restreint.

## 3. Kubernetes (dossier `k8s/`)

Ce que déploie l'étape `Déploiement`, dans le namespace `urban-mobility` :

| Composant | Objet | Détails |
|---|---|---|
| PostgreSQL | StatefulSet (1) + volume 1 Gio | schéma appliqué au premier démarrage via le ConfigMap `postgres-init` (créé depuis `database/postgres/init.sql`) |
| Cassandra | StatefulSet (**3 nœuds**) + volumes 2 Gio | démarrage ordonné nœud par nœud (`OrderedReady`) ; prêt quand le nœud est `UN` dans `nodetool status` ; `nodetool drain` à l'arrêt |
| Pipeline | Deployment (1), stratégie `Recreate` | un seul collecteur : deux instances dupliqueraient les snapshots |
| Backend | Deployment (**2**) + Service `ClusterIP` | mise à jour progressive sans indisponibilité (`maxUnavailable: 0`) |
| Frontend | Deployment (1) + Service `NodePort` 30501 | une seule réplique : l'état d'une session Streamlit vit dans le pod |

**Variables et secrets** : la configuration non sensible est dans le ConfigMap `app-config` ; le mot de passe est dans le Secret `app-secrets`, créé au déploiement.

**Sondes** :
- Backend : *liveness* sur `/api/health/live` (le processus répond, sans dépendance) et *readiness* sur `/api/health` (PostgreSQL joignable). Une panne de Cassandra ne retire donc pas le backend du service : il passe en `degraded` et continue de répondre.
- Frontend : `/_stcore/health`.
- PostgreSQL : `pg_isready`. Cassandra : `nodetool status` (avec un `startupProbe` généreux, jusqu'à 10 minutes).

**Ressources** : requêtes et limites sont définies pour chaque conteneur (Cassandra : 768 Mio demandés, 1 Gio maximum, tas JVM de 384 Mo). Les conteneurs applicatifs tournent en non-root (UID 1000) sans élévation de privilèges.

**Images** : les manifests contiennent `${IMAGE_PREFIX}` et `${IMAGE_TAG}`, substitués par `ci/deploy.sh` avec `envsubst` (seules ces deux variables : `${POD_IP}` des sondes Cassandra reste intact). Les manifests ne s'appliquent donc pas directement avec `kubectl apply -k` : il faut passer par `ci/deploy.sh`.

### Vérification du déploiement (`ci/verify-deploy.sh`)

1. attend que PostgreSQL et les trois nœuds Cassandra soient prêts (jusqu'à 15 minutes) ;
2. attend que les trois Deployments soient déployés ;
3. contrôle que l'image de chaque Deployment est exactement celle qui vient d'être publiée (`<préfixe>/urban-mobility-<service>:<hash du commit>`) : la version déployée est bien la version validée ;
4. interroge les services **depuis l'intérieur du cluster**, via leurs noms DNS : `backend` (`/api/health/live` et `/api/health`) et `frontend` (`/_stcore/health`) ;
5. en cas d'échec, affiche des diagnostics (pods, événements, journaux) avant de faire échouer le build.

## 4. Mise en route

Prérequis : Docker Desktop (au moins 7 Go de RAM alloués), `kubectl`, `minikube`.

```bash
# 1. .env : choisir les mots de passe (voir .env.example), puis SonarQube (voir tests-sonarqube.md)
docker compose -f docker-compose.sonar.yml up -d && python sonar/setup.py

# 2. Minikube. La version de Kubernetes est imposée (voir §6).
minikube start --driver=docker --memory=4096 --cpus=3 --kubernetes-version=v1.34.1
sh ci/minikube-kubeconfig.sh          # écrit KUBECONFIG_B64 dans .env

# 3. Jenkins (renseigner DOCKERHUB_USERNAME et DOCKERHUB_TOKEN dans .env avant, pour publier)
docker compose -f docker-compose.jenkins.yml -f docker-compose.jenkins.minikube.yml up -d --build
# http://localhost:8080  (admin / JENKINS_ADMIN_PASSWORD) puis « Build Now » sur urban-mobility
```

Une fois déployé : `minikube service frontend -n urban-mobility` ouvre le tableau de bord. Le démarrage complet du cluster Cassandra prend environ 5 à 6 minutes.

L'ordre est important : le `kubeconfig` embarque l'IP de Minikube, et Jenkins doit être sur le réseau Docker de Minikube pour atteindre l'API Kubernetes. Si Minikube est recréé, relancer `ci/minikube-kubeconfig.sh` puis redémarrer Jenkins.

## 5. Vérifications réalisées

Sur cette machine, avec les vrais composants (Docker Desktop, SonarQube, Minikube, Jenkins) :

- **Pipeline complet vert dans Jenkins** : les 8 étapes ont réussi sur le commit testé. Les tests (175 passés, couverture 97,07 %), l'analyse SonarQube (Quality Gate « Passed »), le build des trois images, la publication sur Docker Hub, le déploiement sur Minikube et la vérification (`Déploiement vérifié`, `Finished: SUCCESS`).
- **Publication réelle** : les trois images ont été poussées sur Docker Hub avec le jeton du fichier `.env`, puis tirées par Minikube depuis Docker Hub pour le déploiement. Le journal montre `Login Succeeded` et la valeur du jeton masquée (`****`).
- **Déploiement distant** : `kubectl` s'exécute dans le conteneur Jenkins, avec le credential `kubeconfig`, vers l'API de Minikube sur le réseau Docker. Aucun accès direct à l'hôte.
- **Cluster applicatif** : 8 pods prêts (3 Cassandra, PostgreSQL, 2 backend, frontend, pipeline) ; `nodetool status` : les trois nœuds `UN` ; la collecte écrit dans les deux bases (`cassandra_loaded = true`).
- **Mise à jour des applications** : le déploiement a remplacé les pods applicatifs (images locales préchargées, puis images Docker Hub) sans redémarrer les bases : les pods Cassandra et PostgreSQL gardent leur ancienneté. La stratégie `maxUnavailable: 0` du backend est configurée mais l'absence d'interruption n'a pas été mesurée.
- **Python 3.11 dans Jenkins** : les builds suivants ont tourné en CPython 3.11.11, et un build lancé avec `DEPLOY=false` a bien sauté les étapes `Publication`, `Déploiement` et `Vérification` (message `skipped due to when conditional`).
- **Déclenchement automatique** : l'interrogation du dépôt toutes les 5 minutes a lancé un build de lui-même après un nouveau commit, avec `DEPLOY=true` par défaut : il a donc publié et déployé. Pour éviter ces publications involontaires, mettre `DEPLOY` à faux par défaut ou limiter la branche suivie.

## 6. Problèmes rencontrés

- **Minikube ne démarrait pas** avec sa version de Kubernetes par défaut (v1.37) sur Docker Desktop/WSL2 : l'apiserver n'apparaissait jamais. La version v1.34.1 fonctionne ; elle est imposée dans les commandes ci-dessus et correspond à la version du `kubectl` de l'image Jenkins.
- **Python 3.13 dans Jenkins** au lieu de 3.11 : corrigé avec `uv` (§2).
- **Local checkout** : pour tester sans pousser de code sur GitHub, j'ai utilisé un dépôt local, ce que Jenkins refuse par défaut. J'ai autorisé cela uniquement dans une surcharge de test, absente du dépôt ; en usage normal, Jenkins clone GitHub.

## 7. Limites

- **Quality Gate bloquant** : le blocage a été constaté avec les scripts en local (un gate rouge a stoppé l'analyse, voir `tests-sonarqube.md`). Dans Jenkins, seul le cas « gate passé » a été joué ; le comportement « gate rouge arrête les étapes suivantes » repose sur la sémantique du pipeline déclaratif, non sur un essai.
- **Accès à GitHub non joué** : dans mes essais Jenkins clonait un dépôt local, pas GitHub. L'accès au fork GitHub (public) n'a pas été joué. Pour un dépôt privé, il faudrait un credential GitHub. Sans accès entrant depuis GitHub, Jenkins interroge le dépôt toutes les 5 minutes (pas de webhook).
- **Jenkins s'exécute en `root` avec le socket Docker monté**, ce qui équivaut à un accès root à l'hôte : acceptable pour un poste de développement, pas pour la production (agents dédiés, Docker rootless ou Kaniko).
- **Pas de retour arrière automatique** : si la vérification échoue, les diagnostics sont affichés mais l'ancienne version n'est pas restaurée. Les Deployments conservent leur historique : `kubectl rollout undo` est possible à la main.
- **Pas d'Ingress ni de monitoring** dans ce dépôt à ce stade (le frontend est exposé en `NodePort`) ; Prometheus et Grafana relèvent de l'étape suivante.
- **Changer `POSTGRES_PASSWORD` après le premier déploiement** ne modifie pas le mot de passe de la base existante (le volume est déjà initialisé).
- **Mémoire** : SonarQube, Jenkins et Minikube ensemble occupent environ 6 Go ; sur une machine à 8 Go, fermer la pile Docker Compose applicative avant.
