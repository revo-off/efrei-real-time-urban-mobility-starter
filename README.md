# Real-Time Urban Mobility Intelligence

**EFREI – M2 DE2 – Intégration et déploiement continus (CI/CD) – Projet individuel**

Plateforme de supervision d'une flotte de vélos électriques Dott à Paris : collecte périodique des données ouvertes (Dott GBFS, Open-Meteo), stockage PostgreSQL + Cassandra, API FastAPI, tableau de bord Streamlit, et chaîne CI/CD complète (Jenkins, SonarQube, Docker Hub, Kubernetes).

## Architecture

```mermaid
flowchart LR
  Dott[Dott GBFS] --> ETL
  Meteo[Open-Meteo] --> ETL
  ETL[Pipeline Python<br/>collecte, validation, ETL] --> PG[(PostgreSQL<br/>état courant)]
  ETL --> CA[(Cassandra x3, RF=3<br/>historique)]
  PG --> API[API FastAPI]
  CA --> API
  API --> UI[Dashboard Streamlit]
```

| Composant | Dossier | Rôle |
|---|---|---|
| Pipeline ETL | `data_pipeline/` | collecte, nettoyage, normalisation (batterie en %, autonomie en km), chargement des deux bases |
| API | `backend/` | KPI, véhicules, carte (GeoJSON), statistiques, historique, santé |
| Dashboard | `frontend/` | KPI, carte colorée selon la batterie, graphiques, filtres, actualisation |
| Schémas | `database/` | PostgreSQL (`init.sql`) et Cassandra (`schema.cql`) |
| Kubernetes | `k8s/` | manifests (StatefulSets PostgreSQL et Cassandra x3, Deployments, Services) |
| CI/CD | `Jenkinsfile`, `ci/`, `jenkins/`, `sonar/` | pipeline Jenkins, scripts d'étapes, SonarQube |
| Tests | `tests/` | 175 tests, couverture 97 % |

## Démarrage rapide (Docker Compose)

```bash
cp .env.example .env          # puis choisir POSTGRES_PASSWORD
docker compose up -d --build  # postgres, cassandra x3, pipeline, backend, frontend
```

| Service | URL |
|---|---|
| Dashboard | http://localhost:8501 |
| API et documentation Swagger | http://localhost:8000/api/docs |

Le cluster Cassandra met 3 à 4 minutes à être complet ; la première collecte suit. Les variables d'environnement sont décrites dans `.env.example` (le vrai `.env` n'est jamais versionné).

## Tests et qualité

```bash
sh ci/run-tests.sh                                   # tests + couverture (seuil 80 %) dans reports/
docker compose -f docker-compose.sonar.yml up -d && python sonar/setup.py   # une fois
sh ci/run-sonar.sh                                   # analyse SonarQube + Quality Gate
```

## CI/CD

`Jenkinsfile` : Checkout, Préparation, Tests, Analyse qualité, Build Docker, Publication (Docker Hub), Déploiement (Kubernetes), Vérification. Jenkins tourne dans Docker : `docker compose -f docker-compose.jenkins.yml up -d --build`. Une CI simplifiée (tests avec seuil de couverture) tourne aussi sur GitHub Actions (`.github/workflows/ci.yml`).

## Documentation

| Document | Contenu |
|---|---|
| [docs/collecte-etl-stockage.md](docs/collecte-etl-stockage.md) | collecte, ETL, règle de disponibilité, rôle de PostgreSQL et Cassandra, cluster RF=3 |
| [docs/backend-api.md](docs/backend-api.md) | endpoints, filtres, erreurs, sécurité |
| [docs/dashboard-streamlit.md](docs/dashboard-streamlit.md) | dashboard, filtres, actualisation |
| [docs/tests-sonarqube.md](docs/tests-sonarqube.md) | tests, couverture, périmètre exclu, Quality Gate |
| [docs/jenkins-cicd.md](docs/jenkins-cicd.md) | pipeline Jenkins, credentials, Kubernetes, vérification |

## Règles

- Aucun secret dans Git, les images ou les logs : tout passe par `.env` (ignoré) et les credentials Jenkins.
- « Disponible » = ni désactivé ni réservé : une **estimation**, pas une garantie commerciale.

## Reste à réaliser (cahier des charges)

- Déploiement sur un cluster Kubernetes **distant** (VPS ou cloud) : le déploiement actuel a été validé sur Minikube.
- Procédure documentée de retour à une version précédente (rollback).
- Cassandra : scénarios ONE / QUORUM / ALL et simulations de panne, exécutés et commentés (§5.8).
- Monitoring Prometheus et Grafana (§5.9, dossier `monitoring/`).
- Vidéo de présentation.
