# 5.4 Tests automatisés, couverture et SonarQube

Ce document explique la stratégie de tests, la configuration de la couverture, l'analyse SonarQube (lancé dans Docker), le Quality Gate bloquant et le pipeline Jenkins.

## 1. Vue d'ensemble

```
Jenkinsfile ──> ci/run-tests.sh ──> pytest + couverture (conteneur python:3.11)
            │                        └─> reports/{junit.xml, coverage.xml, htmlcov/, commit.txt}
            └─> ci/run-sonar.sh ──> sonar-scanner (conteneur) ──> SonarQube ──> Quality Gate
                                          │                                       │
                                          └── échec du build si le gate est rouge ┘
```

| Fichier | Rôle |
|---|---|
| `tests/` | 175 tests (voir §2) |
| `.coveragerc` | périmètre de la couverture et seuil de 80 % |
| `ci/test.sh` | tests + rapports, dans un environnement Python 3.11 |
| `ci/run-tests.sh` | lance `ci/test.sh` dans un conteneur Docker (local et Jenkins) |
| `ci/run-sonar.sh` | vérifie le commit, lance l'analyse et attend le Quality Gate |
| `docker-compose.sonar.yml` | SonarQube Community + sa base PostgreSQL dédiée |
| `sonar-project.properties` | périmètre de l'analyse Sonar |
| `sonar/setup.py` | crée le projet, le Quality Gate et le jeton (reproductible) |
| `Jenkinsfile` | pipeline : tests, analyse, Quality Gate |
| `.github/workflows/ci.yml` | tests avec seuil de couverture sur GitHub Actions |

## 2. Tests

| Fichier | Couvre | Tests |
|---|---|---|
| `test_transform.py` | **transformations ETL** et règles métier : conversions batterie/autonomie, rejets, doublons, règle de disponibilité, fraîcheur, météo, retries | 39 |
| `test_pipeline_run.py` | **orchestration** : statuts `success`/`partial`/`failed`, panne de Dott, de la météo, de PostgreSQL, de Cassandra, boucle périodique, arrêt propre, code de sortie | 14 |
| `test_storage.py` | **persistance** : SQL émis vers PostgreSQL, écritures des 4 tables Cassandra, `LOCAL_QUORUM`, reconnexion après panne, schéma CQL | 11 |
| `test_backend.py` | **endpoints API** : KPI, liste, filtres, pagination, tri, GeoJSON, statistiques, historique, santé, erreurs 404/422/503/500, injection SQL | 41 |
| `test_backend_db.py` | accès bases du backend : pool PostgreSQL en lecture seule, connexion cassée écartée, session Cassandra, arrêt propre | 12 |
| `test_clients_config.py`, `test_dott_api.py`, `test_weather_api.py` | clients Dott/Open-Meteo : réseau, statut HTTP, JSON invalide, flux manquants ; configuration | 20 |
| `test_frontend.py` | dashboard : règles de couleur, client API, graphiques, **page complète** (`AppTest`) | 38 |

Les **comportements critiques** testés explicitement : une panne de Cassandra ne perd pas le snapshot PostgreSQL ; une panne de Dott ne détruit pas l'état courant ; une API ne divulgue ni mot de passe ni détail interne dans ses erreurs ; les requêtes SQL restent paramétrées ; la sélection d'un véhicule ne plante pas la page.

Tous les tests tournent sans service externe (bases et API simulées), donc rapidement (environ 20 s) et de façon déterministe.

## 3. Couverture

**Mesure** : couverture de **lignes** (`coverage.py`), sans couverture de branches. SonarQube affiche la même valeur, car il lit `reports/coverage.xml`.

**Périmètre** (`.coveragerc`) : `backend/`, `data_pipeline/` et `frontend/`, c'est-à-dire tout le code applicatif Python. L'option `source` compte aussi les fichiers qu'aucun test n'importe, à 0 %, donc oublier un module fait baisser le taux au lieu de passer inaperçu.

**Résultat : 97,1 %** (1 360 lignes couvertes sur 1 401), seuil exigé : 80 %.

| Zone | Couverture |
|---|---|
| `backend/` | 89 à 100 % par fichier |
| `data_pipeline/` | 95 à 100 % par fichier |
| `frontend/` | 88 à 100 % par fichier |

### Périmètre exclu de la couverture

Un seul groupe de fichiers est exclu, dans `.coveragerc` **et** `sonar.coverage.exclusions` (les deux listes doivent rester identiques) :

| Exclusion | Raison |
|---|---|
| `**/__init__.py` | fichiers vides ou ne contenant qu'une docstring : aucune logique |
| `data_pipeline/__main__.py` | point d'entrée de 3 lignes qui appelle `pipeline.main()`, lui-même testé |

Ces fichiers restent **analysés** par SonarQube (bugs, vulnérabilités, code smells) ; seule leur couverture n'est pas exigée. Rien d'autre n'est exclu : les modules les plus difficiles à tester (accès aux bases, boucle principale du pipeline) sont couverts par des tests avec doublures plutôt qu'exclus.

Les fichiers de tests (`tests/`) ne comptent pas dans la couverture : ils sont déclarés comme tests (`sonar.tests`).

**Lignes non couvertes (41)** : principalement des branches d'erreur de l'interface (`frontend/app.py`, 25 lignes) et quelques cas limites de validation. La liste exacte est dans `reports/htmlcov/index.html`.

## 4. SonarQube dans Docker

### Démarrage

1. Dans `.env` (voir `.env.example`), choisir `SONAR_DB_PASSWORD` et `SONAR_ADMIN_PASSWORD` (12 caractères minimum).
2. Démarrer et configurer :

```bash
docker compose -f docker-compose.sonar.yml up -d
python sonar/setup.py
```

Le premier démarrage prend environ 1 à 2 minutes. L'interface est sur **http://localhost:9000** (login `admin`, mot de passe `SONAR_ADMIN_PASSWORD`).

`docker-compose.sonar.yml` est **indépendant** de la pile applicative (projet Compose `urban-mobility-sonar`, volumes et réseau propres) : un `docker compose down -v` de l'application ne touche pas aux analyses. Il utilise SonarQube Community avec sa base PostgreSQL dédiée, et désactive le `mmap` d'Elasticsearch pour fonctionner sur Docker Desktop sans réglage de l'hôte.

### Ce que fait `sonar/setup.py`

Script sans dépendance, **idempotent** (relançable) :
1. attend que SonarQube soit `UP` ;
2. remplace le mot de passe initial `admin/admin` par `SONAR_ADMIN_PASSWORD` ;
3. crée le projet `urban-mobility` ;
4. crée le Quality Gate « Urban Mobility » et **réconcilie ses conditions** avec la liste du script (une condition modifiée à la main dans l'interface est remise à la valeur attendue) ;
5. l'affecte au projet ;
6. génère un jeton d'analyse et l'écrit dans `.env` (`SONAR_TOKEN`, fichier ignoré par Git).

Aucun secret n'est versionné : `.env.example` ne contient que des valeurs factices.

## 5. Quality Gate

Le Quality Gate « Urban Mobility » porte sur **l'ensemble du code** (et non seulement le nouveau code), pour que le seuil de 80 % soit directement lisible dans SonarQube.

| Condition (bloquante) | Seuil | Résultat actuel |
|---|---|---|
| Couverture | **≥ 80 %** | 97,1 % |
| Duplication de lignes | **< 3 %** | 0,0 % |
| Fiabilité (bugs) | note A | A (0 bug) |
| Sécurité (vulnérabilités) | note A | A (0 vulnérabilité) |
| Maintenabilité (code smells) | note A | A (0 code smell) |
| Points sensibles de sécurité relus | 100 % | aucun point sensible |

Où le voir : SonarQube, projet « Urban Mobility Intelligence », onglet **Overall Code** : la couverture, la duplication et chaque condition y sont affichées avec leur seuil. Administration : *Quality Gates* > « Urban Mobility ».

### Un gate qui bloque vraiment

Le premier passage de l'analyse a **échoué** : SonarQube a trouvé un bug (note de fiabilité C, au lieu de A exigé) et un code smell. Le build s'est arrêté avec un code de sortie non nul. Les deux défauts étaient réels et ont été corrigés :
- `frontend/theme.py` : détection de NaN par `pct != pct` (idiome obscur) remplacée par `math.isnan` ;
- `backend/app/main.py` : la fermeture des bases dans le gestionnaire de cycle de vie pouvait être sautée si l'arrêt survenait sur une erreur ; elle est désormais dans un `finally`.

Après correction, l'analyse suivante a passé le gate. Les conditions sont évaluées par SonarQube lui-même, et le scanner (`sonar.qualitygate.wait=true`) attend ce verdict : un gate rouge fait échouer `ci/run-sonar.sh`, donc le build.

## 6. Le rapport correspond au code analysé

Plusieurs garde-fous pour qu'un rapport ne puisse pas décrire une autre version du code :

1. `ci/run-tests.sh` supprime `reports/` puis régénère tous les rapports à chaque exécution.
2. Il y écrit le **commit testé** (`reports/commit.txt`).
3. `ci/run-sonar.sh` **refuse de lancer l'analyse** si ce commit diffère du `HEAD` courant, et avertit s'il reste des modifications non committées.
4. L'analyse est étiquetée avec ce commit (`sonar.projectVersion`) et sa révision complète (`sonar.scm.revision`).
5. Dans Jenkins, tests et analyse s'exécutent dans le **même build, sur le même espace de travail**.

Vérifié : `HEAD` = `reports/commit.txt` = version de l'analyse dans SonarQube (`64be91e`).

**Réserve** : le commit identifie le code seulement si les modifications sont committées avant l'analyse. Lors de mon essai, des changements non committés existaient ; le script l'a signalé par un avertissement. En Jenkins, le `checkout scm` garantit un espace de travail propre.

## 7. Pipeline Jenkins

`Jenkinsfile` à la racine, trois étapes :

| Étape | Action | Échec si |
|---|---|---|
| Checkout | `checkout scm` | |
| Tests et couverture | `ci/run-tests.sh`, puis publication de `junit.xml` (onglet Tests de Jenkins) et archivage de `reports/` (rapport HTML de couverture : `reports/htmlcov/index.html`) | un test échoue, ou couverture < 80 % |
| SonarQube et Quality Gate | `ci/run-sonar.sh` | un test/rapport ne correspond pas au commit, ou **Quality Gate rouge** |

**Prérequis** : l'agent Jenkins dispose de `docker` et `git` ; un credential « Secret text » nommé `sonar-token` contient le jeton (la valeur de `SONAR_TOKEN` dans `.env`). Si Jenkins tourne lui-même dans Docker, il doit rejoindre le réseau `urban-mobility-sonar` (ou définir `SONAR_NETWORK` et `SONAR_SCAN_URL`).

**Choix : scripts shell plutôt que plugins.** Le `Jenkinsfile` appelle les mêmes scripts que ceux lancés en local, donc ce qui est testé à la main est ce que Jenkins exécute. Cela évite de dépendre du plugin « SonarQube Scanner » et de `waitForQualityGate` (qui exige un webhook SonarQube vers Jenkins) : l'attente du verdict est faite par le scanner lui-même.

## 8. Lancer l'ensemble en local

```bash
sh ci/run-tests.sh      # tests + couverture  -> reports/
sh ci/run-sonar.sh      # analyse + Quality Gate (SonarQube démarré, jeton dans .env)
```

Rapport de couverture lisible : ouvrir `reports/htmlcov/index.html`.

## 9. Vérifications réalisées

- Les 175 tests passent, couverture 97,1 %.
- SonarQube (Docker) : analyse réussie, couverture 97,1 % **identique** au rapport local, 0 bug, 0 vulnérabilité, 0 code smell, 0,0 % de duplication, Quality Gate « Passed ».
- Un premier passage a échoué sur un vrai bug, avec arrêt du build (§5).
- Les scripts `ci/*.sh` ont été exécutés de bout en bout sur la machine de développement.

## 10. Limites

- **Le `Jenkinsfile` n'a pas été exécuté dans un vrai Jenkins** (aucune instance Jenkins n'est fournie dans ce dépôt). Les scripts qu'il appelle ont été exécutés ; ce qui reste à valider est l'enchaînement côté Jenkins : le credential `sonar-token` et l'accès de l'agent à Docker et au réseau de SonarQube.
- La couverture mesurée est la couverture de **lignes** : elle ne détecte pas une branche `if`/`else` dont un seul côté est testé. Une mesure de branches est activable (`branch = True` dans `.coveragerc`) au prix d'un taux plus bas.
- La couverture est mesurée sur des tests avec bases **simulées**. Le SQL réel n'est pas exécuté dans cette suite : il a été vérifié manuellement contre la pile Docker (voir les documents du backend et du pipeline). Un test d'intégration avec de vraies bases dans la CI serait la suite logique.
- L'édition Community de SonarQube n'analyse pas les branches ni les pull requests : seule la branche principale est suivie.
- Les conditions du gate portent sur le code entier. Une dette existante ne peut donc pas être masquée par un « nouveau code » propre, mais le gate peut aussi échouer à cause d'un défaut ancien.
