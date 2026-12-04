# 5.2 API Backend (FastAPI)

Ce document explique la conception de l'API REST de `/backend`, qui sert le tableau de bord à partir des données collectées par le pipeline (voir `collecte-etl-stockage.md`).

## 1. Architecture

```
Dashboard ──HTTP/JSON──> FastAPI (backend) ──> PostgreSQL : état courant (dernier snapshot)
                                          └──> Cassandra  : historique (séries temporelles)
```

| Fichier | Rôle |
|---|---|
| `backend/app/main.py` | création de l'application (`create_app`), CORS, routeurs, OpenAPI |
| `backend/app/routers/health.py` | `/api/health` |
| `backend/app/routers/fleet.py` | état courant : KPI, véhicules, carte, statistiques, snapshots, météo (PostgreSQL) |
| `backend/app/routers/history.py` | historique : trajectoire d'un véhicule, séries KPI, météo (Cassandra) |
| `backend/app/filters.py` | filtres communs → clause `WHERE` paramétrée |
| `backend/app/schemas.py` | modèles de réponse (contrat visible dans Swagger) |
| `backend/app/errors.py` | enveloppe d'erreur unique et gestionnaires d'exceptions |
| `backend/app/db.py` | pool PostgreSQL, session Cassandra, connexions paresseuses |
| `backend/Dockerfile`, `docker-compose.yml` | image et service (port 8000) |
| `tests/test_backend.py` | tests de l'API avec de fausses bases |

**Répartition PostgreSQL / Cassandra.** Ce qui répond à « où en est le parc maintenant ? » (KPI, liste, carte, statistiques) lit PostgreSQL, où chaque véhicule est stocké une seule fois dans son dernier état, avec filtres et agrégats SQL simples. Ce qui répond à « comment cela a évolué ? » (trajectoire d'un véhicule, séries KPI, météo) lit Cassandra, dont les tables sont modélisées pour ces requêtes (clés de partition détaillées dans le document du pipeline).

**Périmètre « parc actuel ».** Les endpoints d'état courant ne portent que sur les véhicules du **dernier snapshot réussi ou partiel** (`last_snapshot_id`). Un véhicule absent du dernier flux (par exemple loué entre-temps) n'y figure donc pas, mais reste consultable via `GET /api/vehicles/{bike_id}`.

## 2. Documentation interactive

Générée automatiquement par FastAPI à partir du code (paramètres, bornes, modèles de réponse, codes d'erreur) :

- Swagger UI : <http://localhost:8000/api/docs>
- ReDoc : <http://localhost:8000/api/redoc>
- Schéma OpenAPI : <http://localhost:8000/api/openapi.json>

Tous les endpoints sont sous `/api` (pratique pour un futur reverse proxy ou Ingress Kubernetes). L'API est en lecture seule (`GET` uniquement).

## 3. Endpoints

### Santé

| Endpoint | Description |
|---|---|
| `GET /api/health` | État de PostgreSQL, de Cassandra et fraîcheur des données (readiness) |
| `GET /api/health/live` | vivacité du processus, **sans aucune dépendance** (toujours 200) : utilisé par le `HEALTHCHECK` Docker |

Statuts : `ok` (tout va bien), `degraded` (PostgreSQL répond, mais Cassandra est en panne ou la dernière collecte date de plus de `DATA_STALE_AFTER_SECONDS`, 900 s par défaut, ou aucune collecte n'a eu lieu), `down` (PostgreSQL indisponible). Code HTTP : **200** pour `ok` et `degraded`, **503** pour `down`. Cassandra ne sert que l'historique : sa panne dégrade le service sans le rendre inutilisable, d'où ce choix. Les erreurs de dépendances sont réduites à un nom de classe (ex. `OperationalError`) pour ne rien divulguer de l'infrastructure.

### État courant (PostgreSQL)

| Endpoint | Description |
|---|---|
| `GET /api/kpis` | total, disponibles, désactivés, réservés, taux de disponibilité, batterie et autonomie moyennes, batteries faibles (seuil `low_battery_threshold`, 20 % par défaut), véhicules périmés, météo du snapshot |
| `GET /api/vehicles` | liste paginée, triable |
| `GET /api/vehicles/geojson` | `FeatureCollection` de points (`[lon, lat]`) pour la carte |
| `GET /api/vehicles/{bike_id}` | détail d'un véhicule (404 si inconnu) |
| `GET /api/stats/battery-distribution` | histogramme de la batterie (`bins` de 2 à 20, classes vides renvoyées à 0, `unknown_count` pour les batteries inconnues) |
| `GET /api/stats/range-distribution` | histogramme de l'autonomie (`bin_km` de 1 à 50, classes contiguës de 0 à la classe maximale, `unknown_count`) |
| `GET /api/stats/status-breakdown` | répartition des statuts en catégories **exclusives** (`disabled` > `reserved` > `available` > `unknown`), les quatre toujours renvoyées, somme = total filtré |
| `GET /api/stats/vehicle-types` | répartition par type : nombre, disponibles, batterie moyenne |
| `GET /api/snapshots` | dernières collectes avec leurs compteurs de qualité (reçus, valides, rejetés, doublons) |
| `GET /api/weather/current` | dernière observation météo |

### Historique (Cassandra)

| Endpoint | Description |
|---|---|
| `GET /api/vehicles/{bike_id}/history` | points (date, position, batterie, autonomie, disponibilité), triés du plus ancien au plus récent, prêts pour un graphique |
| `GET /api/timeseries/kpis` | une ligne par snapshot : véhicules valides, disponibles, **critiques (< 20 %)**, batterie moyenne (`vehicles_critical` vaut `null` pour les snapshots antérieurs à l'ajout de cet indicateur) |
| `GET /api/weather/history` | observations météo dans le temps |

Paramètres communs : `since` et `until` (ISO 8601, UTC si sans fuseau). Par défaut, les 24 dernières heures. La fenêtre est limitée à **31 jours** pour borner le coût des lectures, et `since` doit précéder `until`. L'historique d'un véhicule accepte en plus `limit` (1 à 5000, défaut 2000). Un véhicule sans historique sur la période renvoie une liste vide, pas une erreur.

## 4. Filtres

Les mêmes paramètres de filtrage s'appliquent à `/kpis`, `/vehicles`, `/vehicles/geojson` et `/stats/*`. Ainsi, quand l'utilisateur filtre dans le dashboard, les KPI, les graphiques et la carte restent cohérents entre eux.

| Paramètre | Effet | Validation |
|---|---|---|
| `available` | `true` / `false` : disponibilité estimée | booléen |
| `stale` | véhicules à remontée périmée / fraîche | booléen |
| `vehicle_type` | type de véhicule exact | texte |
| `min_battery`, `max_battery` | bornes de batterie (%) | 0 à 100 |
| `min_range_km` | autonomie minimale | ≥ 0 |
| `min_lat`, `max_lat`, `min_lon`, `max_lon` | emprise géographique (visible sur la carte) | bornes de latitude/longitude |

Les bornes inversées (`min_battery` > `max_battery`, etc.) sont rejetées en 422. Les véhicules dont la batterie est inconnue sont exclus dès qu'un filtre de batterie est posé (comparaison SQL avec `NULL`), ce qui est le comportement attendu.

Pagination et tri de `/vehicles` : `limit` (1 à 1000, défaut 100), `offset`, `sort_by` (`bike_id`, `battery_pct`, `range_km`, `last_reported`), `order` (`asc`/`desc`). Les valeurs `NULL` sont toujours triées en dernier. `/kpis` accepte aussi `low_battery_threshold` (défaut 20 %).

### Exemples

```bash
curl "http://localhost:8000/api/kpis?available=true&min_battery=50"
curl "http://localhost:8000/api/vehicles?min_battery=80&sort_by=battery_pct&order=desc&limit=10"
curl "http://localhost:8000/api/vehicles/geojson?min_lat=48.85&max_lat=48.87&min_lon=2.33&max_lon=2.37"
curl "http://localhost:8000/api/stats/battery-distribution?bins=5"
curl "http://localhost:8000/api/vehicles/<BIKE_ID>/history?since=2026-12-04T08:00:00Z"
curl "http://localhost:8000/api/timeseries/kpis"
```

## 5. Gestion des erreurs

Toute erreur a la même forme, quel que soit l'endpoint, pour que le frontend n'ait qu'un seul cas à traiter :

```json
{ "error": { "code": "validation_error", "message": "Paramètres de requête invalides.",
             "details": [ { "field": "limit", "message": "Input should be greater than or equal to 1" } ] } }
```

| Statut | `code` | Quand |
|---|---|---|
| 404 | `not_found` | route inconnue |
| 404 | `vehicle_not_found` | `bike_id` inconnu |
| 404 | `no_data` | `/kpis` ou `/weather/current` alors qu'aucune collecte n'a eu lieu |
| 405 | `method_not_allowed` | méthode autre que `GET` |
| 422 | `validation_error` | paramètre hors bornes, énumération invalide, bornes inversées, fenêtre > 31 jours, date illisible |
| 503 | `database_unavailable` | PostgreSQL ou Cassandra injoignable (réessayable) |
| 500 | `internal_error` | erreur inattendue |

Choix de conception :
- **Les messages 503 et 500 sont génériques.** Un mot de passe ou un hôte présent dans l'exception du pilote ne doit jamais atteindre le client ; le test `test_postgres_down_gives_503_and_unexpected_gives_500_without_details` le vérifie.
- **Listes vides plutôt que 404** sur `/vehicles`, `/geojson`, `/stats/*` quand aucune collecte n'existe : le dashboard peut afficher « aucune donnée » sans traiter une erreur. Seuls `/kpis` et `/weather/current`, qui renvoient un objet unique, répondent 404 `no_data`.
- **Connexions paresseuses et non mémorisées en cas d'échec.** L'API démarre même si les bases ne sont pas prêtes, et se rétablit seule dès qu'elles reviennent. Une connexion PostgreSQL cassée est retirée du pool, et la session Cassandra est recréée après une erreur.

## 6. Sécurité et robustesse

- **Injection SQL** : les valeurs fournies par le client sont toujours des paramètres (`%s`), jamais concaténées. Le seul fragment dynamique est le nom de colonne du tri, pris dans une **liste blanche** (et déjà restreint par une énumération). Un test envoie `x'; DROP TABLE vehicles;--` et vérifie qu'il reste un paramètre.
- **Lecture seule** : les connexions PostgreSQL sont ouvertes en `readonly` + `autocommit`. L'API ne peut donc pas modifier les données, même en cas de bug.
- **CORS** : seules les origines de `CORS_ORIGINS` (dashboard Streamlit `:8501` et React `:3000` par défaut) et la méthode `GET` sont autorisées.
- **Bornes de volume** : `limit` plafonné (1000 pour la liste, 10 000 pour la carte, 5000 pour l'historique), fenêtre d'historique plafonnée à 31 jours, pool PostgreSQL de 10 connexions maximum.
- **Authentification** : non implémentée (hors périmètre du projet). L'API est prévue pour un réseau interne ; à ajouter avant toute exposition publique.

## 7. Configuration

| Variable | Défaut | Rôle |
|---|---|---|
| `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | `localhost`, 5432, `mobility`, `mobility`, vide | connexion PostgreSQL (le mot de passe vient du `.env`) |
| `CASSANDRA_HOSTS`, `CASSANDRA_PORT`, `CASSANDRA_KEYSPACE` | `localhost`, 9042, `mobility` | connexion Cassandra |
| `CORS_ORIGINS` | `http://localhost:8501,http://localhost:3000` | origines autorisées, séparées par des virgules |
| `DATA_STALE_AFTER_SECONDS` | 900 | âge au-delà duquel `/health` signale des données périmées |

Dans `docker-compose.yml`, le service `backend` attend PostgreSQL (`service_healthy`), mais **pas** Cassandra : l'API doit pouvoir démarrer en mode dégradé. Il reçoit les trois nœuds du cluster (`CASSANDRA_HOSTS=cassandra1,cassandra2,cassandra3`) et lit en `LOCAL_QUORUM` : un nœud en panne n'interrompt donc pas les endpoints d'historique (testé). L'image embarque un `HEALTHCHECK` sur `/api/health` et tourne avec un utilisateur non root.

## 8. Lancement et vérification

```bash
docker compose up -d --build        # postgres, cassandra, pipeline, backend
curl http://localhost:8000/api/health
```

Il faut attendre qu'au moins un cycle du pipeline ait abouti (`docker compose logs pipeline`) pour que `/kpis` et `/vehicles` renvoient des données.

**Vérifications réalisées**
- **Essai réel contre la pile Docker :** tous les endpoints ont répondu avec les vraies données. Les cas d'erreur testés (véhicule inconnu, bornes inversées, paramètres invalides, fenêtre trop longue) ont donné le bon code et l'enveloppe attendue.
- **Tests automatisés :** 40 tests dans `tests/test_backend.py` utilisent de fausses bases (`FakePG`, `FakeCassandra`) injectées via `dependency_overrides`. Ils couvrent :
  - les trois états de santé et la fraîcheur des données ;
  - les valeurs des KPI et le passage des filtres à la requête SQL ;
  - la pagination, le tri et la validation des paramètres ;
  - l'injection SQL, le GeoJSON et l'histogramme ;
  - l'historique à cheval sur deux mois, les pannes de bases et l'absence de fuite d'informations dans les messages d'erreur.
- **Couverture :** le code du backend est couvert à 86–100 % par fichier, sauf `db.py` (39 %), qui contient le code de connexion réel et n'est exercé que par l'essai Docker. L'ensemble de la suite (backend et pipeline) atteint 76 %, sous l'objectif de 80 % du sujet : il reste à couvrir `pipeline.py`, `storage_*.py` et `db.py`.
- **Intégration continue :** la CI GitHub Actions lance ces tests et construit l'image `backend`.

## 9. Limites et pistes

- Pas d'authentification ni de limitation de débit.
- Les tests du backend ne valident pas le SQL contre une vraie base : une erreur de syntaxe SQL ne serait détectée que par l'essai Docker. Un test d'intégration avec PostgreSQL en service de CI comblerait ce manque.
- `/vehicles/geojson` peut renvoyer jusqu'à 10 000 points (environ 2 Mo) : le dashboard devrait filtrer par emprise de carte, ou la carte devrait grouper les points.
- Les dates de `last_reported` dans les propriétés GeoJSON utilisent le format `+00:00`, et `Z` ailleurs : les deux sont de l'ISO 8601 valide.
- Les séries Cassandra sont lues jour par jour (une requête par partition) : une fenêtre de 31 jours fait 32 requêtes. Acceptable à cette échelle ; un cache serait utile pour un fort trafic.
