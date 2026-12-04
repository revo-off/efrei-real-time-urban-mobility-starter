# 5.1 Collecte, ETL et stockage

Ce document explique les choix de conception et le travail réalisé pour le pipeline de données : collecte Dott GBFS + Open-Meteo, nettoyage, normalisation, et persistance dans PostgreSQL et Cassandra. Tout tourne sous Docker.

## 1. Vue d'ensemble

```
Dott GBFS (free_bike_status) ─┐                       ┌─> PostgreSQL : état courant + journal des collectes
                              ├─> extract ─> clean ───┤
Open-Meteo (current)  ────────┘   (retries)  (pandas)  └─> Cassandra  : historique append-only des snapshots
                          ^
                          └── boucle périodique (COLLECT_INTERVAL_SECONDS, défaut 300 s)
```

| Élément | Fichier |
|---|---|
| Clients API (issus du Starter Kit) | `data_pipeline/api/dott_api.py`, `data_pipeline/api/weather_api.py` |
| Nettoyage / validation / unités (pur, sans I/O) | `data_pipeline/transform.py` |
| Orchestration, retries, boucle périodique | `data_pipeline/pipeline.py` |
| Écriture PostgreSQL | `data_pipeline/storage_postgres.py`, `database/postgres/init.sql` |
| Écriture Cassandra | `data_pipeline/storage_cassandra.py`, `database/cassandra/schema.cql` |
| Conteneurs | `data_pipeline/Dockerfile`, `docker-compose.yml`, `.env.example` |
| Tests | `tests/test_transform.py` |

**Démarrage :** `cp .env.example .env` (changer `POSTGRES_PASSWORD`), puis `docker compose up --build`. Le service `pipeline` attend que PostgreSQL et les trois nœuds Cassandra soient *healthy* avant de démarrer. Le cluster met **3 à 4 minutes** à être complet, car les nœuds rejoignent l'anneau un par un (voir §7). Il faut compter environ 2 Go de RAM pour Cassandra.

## 2. Collecte et fraîcheur

- **Dott** : seul `free_bike_status` est collecté. Le starter précise que `station_information` / `station_status` décrivent des points virtuels, qu'il ne faut pas interpréter comme des stations physiques.
- **Open-Meteo** : conditions actuelles (température, humidité, précipitations, vent) pour les coordonnées configurées (Paris par défaut).
- **Périodicité** : boucle dans le conteneur (`COLLECT_INTERVAL_SECONDS`, 300 s par défaut). Le délai est calculé sur la durée réelle du cycle, donc pas de dérive. `restart: unless-stopped` relance le service s'il plante. `RUN_ONCE=true` permet une exécution unique (utile pour un CronJob Kubernetes ultérieur). L'arrêt (SIGTERM) est propre.
- **Pourquoi pas un cron externe ?** Une boucle simple suffit pour une collecte toutes les 5 min, et évite un service de plus. Le mode `RUN_ONCE` garde la porte ouverte vers un CronJob.
- Chaque collecte reçoit un `snapshot_id` (UUID) et un `collected_at` (UTC, à la seconde) uniques. Les données de tous les véhicules d'un cycle partagent cet horodatage.

## 3. Nettoyage et validation

Les règles sont dans `transform.py` et testées unitairement (44 tests, sans réseau).

| Contrôle | Règle | Sort |
|---|---|---|
| Enregistrement | doit être un objet JSON | rejeté (`not_an_object`) |
| `bike_id` | non nul, non vide | rejeté (`missing_bike_id`) |
| Coordonnées | `lat`/`lon` numériques finies | rejeté (`missing_coordinates`) |
| Coordonnées | lat ∈ [-90, 90], lon ∈ [-180, 180], pas (0, 0) | rejeté (`invalid_coordinates`) |
| Doublons | même `bike_id` | on garde la remontée à `last_reported` la plus récente |
| Batterie | voir §4 | `NULL` si invalide (véhicule conservé, anomalie journalisée) |
| Autonomie | `current_range_meters` ≥ 0 | `NULL` sinon |
| `is_disabled`, `is_reserved` | booléens stricts (0/1 acceptés) | `NULL` sinon |
| `last_reported` | timestamp Unix > 0, pas dans le futur (> 5 min) | `NULL` sinon |
| Fraîcheur | `last_reported` absent ou plus vieux que `STALE_AFTER_MINUTES` | `is_stale = true` |
| Batterie critique | batterie strictement inférieure à `CRITICAL_BATTERY_PCT` (20 %) | comptée dans `snapshots.vehicles_critical` et `fleet_kpis_by_day.vehicles_critical`, pour tracer son évolution |

**Rejeter ou garder ?** Sans identité ni position valide, un véhicule est inutilisable sur une carte : on le rejette. Une batterie ou une date manquante n'empêche pas de localiser le véhicule : on le garde avec un `NULL` plutôt que de perdre l'information. Les compteurs de rejets et d'anomalies sont journalisés et stockés dans `snapshots`.

**Météo** : les quatre mesures doivent être numériques et plausibles (température entre -60 et 60 °C, humidité entre 0 et 100 %, précipitations et vent ≥ 0). Sinon la mesure est ignorée. L'heure locale d'Open-Meteo est convertie en UTC via `utc_offset_seconds`, ce qui évite la dépendance à une base de fuseaux horaires dans l'image.

## 4. Normalisation des unités

- **Batterie (%)** : GBFS fournit `current_fuel_percent` en fraction 0..1, donc ×100. Une valeur dans ]1, 100] est supposée déjà en pourcentage. Hors de [0, 100] : `NULL`. Limite assumée : la valeur `1` est lue comme 100 %, pas comme 1 %.
- **Autonomie (km)** : `current_range_meters / 1000`.
- Pas de colonne `battery` ambiguë : les colonnes s'appellent `battery_pct` et `range_km`.

## 5. Règle de disponibilité

```
is_available = (is_disabled == false) ET (is_reserved == false)
```

- Un indicateur manquant ou invalide donne `is_available = false` (choix prudent : un état inconnu n'est jamais présenté comme disponible).
- **Ce n'est pas une garantie de disponibilité commerciale.** C'est une estimation à partir de deux drapeaux du flux, qui ne tient compte ni d'un vélo physiquement inaccessible, ni d'une batterie vide, ni d'une zone interdite, ni d'un flux en retard. La fraîcheur (`is_stale`) et la batterie sont exposées à part pour que le dashboard puisse affiner.
- **Constat sur les données réelles** : lors des essais, 100 % des véhicules du flux étaient « disponibles » (5036 sur 5036). C'est cohérent avec la nature de `free_bike_status`, qui ne liste que des véhicules libres, donc la règle discrimine très peu ici. Il ne faut pas en conclure que la flotte est entièrement utilisable.

## 6. Gestion des erreurs

| Situation | Comportement |
|---|---|
| Erreur réseau, HTTP ≠ 2xx, JSON invalide, flux absent | Les clients lèvent `GBFSError` / `WeatherAPIError` ; le pipeline réessaie 3 fois avec un backoff exponentiel (2 s, 4 s) |
| Météo indisponible ou invalide | Snapshot `partial` : véhicules stockés, sans météo |
| Dott indisponible, ou aucun véhicule valide | Snapshot `failed` : une ligne de journal est écrite dans PostgreSQL (avec le message d'erreur), rien d'autre. L'état courant n'est pas écrasé |
| PostgreSQL indisponible | Retries, puis cycle abandonné et journalisé ; le service continue au cycle suivant |
| Cassandra indisponible | Retries ; le snapshot reste dans PostgreSQL avec `cassandra_loaded = false` ; reconnexion automatique au cycle suivant |
| Exception inattendue | Interceptée dans la boucle : un cycle raté ne tue pas le service |

Essai réalisé : arrêt du conteneur Cassandra pendant l'exécution. Le pipeline a fait ses 3 tentatives, a loggé l'erreur, a conservé le snapshot dans PostgreSQL avec `cassandra_loaded = false`, puis a repris normalement au redémarrage de Cassandra.

## 7. Rôle de chaque stockage et stratégie d'alimentation

Les deux bases ne sont **pas** répliquées nativement : le pipeline écrit explicitement dans les deux.

### PostgreSQL : état courant et journal

| Table | Contenu | Écriture |
|---|---|---|
| `snapshots` | une ligne par collecte (statut, compteurs de qualité, `cassandra_loaded`, erreur) | `INSERT` |
| `vehicles` | **dernier état connu** de chaque véhicule (PK `bike_id`) | `UPSERT` (`ON CONFLICT DO UPDATE`) |
| `weather_observations` | météo liée à un snapshot (FK) | `INSERT` |

Pourquoi PostgreSQL : l'API et la carte ont besoin de « l'état maintenant », avec filtres (batterie, disponibilité…) et jointures. Le modèle relationnel, les contraintes `CHECK` (bornes de batterie, de coordonnées) et les transactions conviennent bien. Un snapshot est écrit dans **une transaction** : tout ou rien. « Parc actuel » = lignes dont `last_snapshot_id` est le dernier snapshot non échoué. Un véhicule absent d'un flux (par exemple loué) n'est pas supprimé : son `last_snapshot_id` devient simplement ancien.

### Cassandra : historique des snapshots

Le modèle est conçu **par requête**, en insertion seule (jamais de mise à jour des anciennes lignes). Keyspace `mobility` répliqué avec `NetworkTopologyStrategy` (datacenter `datacenter1`, **RF = 3**) : voir « Cluster Cassandra » ci-dessous.

| Table | Requête servie | Clé de partition | Clustering | Justification |
|---|---|---|---|---|
| `vehicle_snapshots_by_hour` | tous les véhicules d'un instant ou d'une plage | `snapshot_hour` (`YYYY-MM-DDTHH`) | `snapshot_ts DESC, bike_id` | borne la partition : ~5 000 véhicules × 12 snapshots/h ≈ 60 000 lignes |
| `vehicle_history_by_bike` | évolution d'un véhicule (batterie, position) | `(bike_id, month)` | `snapshot_ts DESC` | un véhicule produit ~8 600 lignes/mois ; le mois évite une partition non bornée |
| `fleet_kpis_by_day` | séries temporelles des KPI de flotte | `snapshot_date` | `snapshot_ts DESC` | une ligne par snapshot, soit 288 par jour |
| `weather_by_day` | météo dans le temps | `snapshot_date` | `snapshot_ts DESC` | idem |

Les tables sont **dénormalisées** (une écriture par table, pas de jointure) : c'est la règle de modélisation Cassandra. L'ordre `DESC` rend « les N derniers » peu coûteux.

### Cluster Cassandra : 3 nœuds, RF = 3

`docker-compose.yml` déclare trois services, `cassandra1` (nœud d'amorçage, seul port 9042 publié), `cassandra2` et `cassandra3`, avec chacun son volume. Ils forment un seul cluster (`mobility-cluster`) dans un seul datacenter.

- **Démarrage séquentiel** : `cassandra2` attend que `cassandra1` soit *healthy*, et `cassandra3` attend `cassandra2`. Cassandra n'autorise pas deux nœuds à rejoindre l'anneau simultanément, d'où cet enchaînement et la durée de démarrage.
- **Réplication** : RF = 3, donc **chaque ligne est copiée sur les trois nœuds**. Avec RF égal au nombre de nœuds, chacun possède 100 % des données (`nodetool status mobility` l'affiche).
- **Niveau de cohérence** : le pipeline (écritures) et l'API (lectures) utilisent `LOCAL_QUORUM`, soit 2 réplicas sur 3. Une lecture suit donc toujours la dernière écriture (R + W > RF), et **le cluster supporte la perte d'un nœud** sans perte de service ni de données. Avec deux nœuds perdus, les écritures et lectures échouent (le pipeline retombe alors dans le comportement décrit au §6).
- **Contact points** : le pipeline et l'API reçoivent les trois hôtes, donc ils se connectent même si `cassandra1` est tombé ; le pilote découvre ensuite le reste de l'anneau.
- Un cluster à trois nœuds n'apporte pas de capacité supplémentaire ici (RF = 3 stocke tout trois fois), mais de la disponibilité et de la tolérance aux pannes.

**Test réalisé** : `docker compose stop cassandra2` pendant l'exécution. `nodetool status` affiche le nœud `DN`, mais l'API répond toujours en 200 sur les séries historiques, `/api/health` reste `ok`, et les collectes suivantes continuent d'être écrites dans Cassandra (`cassandra_loaded = true`). Le nœud rejoint ensuite l'anneau au redémarrage.

Commandes utiles :

```bash
docker compose exec cassandra1 nodetool status            # état des 3 nœuds (UN = up/normal)
docker compose exec cassandra1 nodetool status mobility   # propriété effective des données (100 % chacun)
docker compose stop cassandra2                            # simuler une panne
docker compose start cassandra2                           # le nœud se resynchronise
```

**Migration depuis l'ancienne configuration (nœud unique, RF = 1)** : le schéma n'est créé que s'il n'existe pas (`IF NOT EXISTS`), il ne modifie pas un keyspace existant. Pour repartir sur le nouveau schéma : `docker compose down -v` (supprime les volumes, donc les données de développement), puis `docker compose up --build`.

### Cohérence entre les deux bases

1. Écriture dans PostgreSQL d'abord (transaction). PostgreSQL est la référence.
2. Écriture dans Cassandra ensuite, puis `snapshots.cassandra_loaded = true`.
3. Si l'étape 2 échoue, le drapeau reste à `false` : l'écart est visible et mesurable (c'est un bon indicateur pour le monitoring).
4. Les insertions Cassandra sont **idempotentes** (même clé primaire donne la même ligne réécrite), donc un rejeu d'un snapshot ne crée pas de doublon.

**Limite connue :** il n'y a pas encore de rejeu automatique des snapshots avec `cassandra_loaded = false`. Les données sont conservées dans PostgreSQL, mais l'historique Cassandra garde un trou. Un job de rattrapage est possible mais n'est pas implémenté.

## 8. Vérification effectuée

- 44 tests unitaires (`pytest`) : conversions, rejets, doublons, règle de disponibilité, fraîcheur, météo, retries. Exécutés en Python 3.11, comme l'image Docker.
- Exécution réelle de la pile Docker contre les API publiques : snapshots `success`, 5 029 à 5 036 véhicules par collecte, aucun rejet. Les comptes PostgreSQL et Cassandra concordent (10 072 lignes pour 2 snapshots × 5 036 véhicules). Météo enregistrée avec l'heure UTC correcte.
- Simulation de panne Cassandra (§6).

## 9. Commandes de vérification des données

La pile doit tourner (`docker compose up -d`) et au moins un cycle doit avoir abouti (`docker compose logs pipeline`). Les commandes s'exécutent depuis la racine du dépôt. Les noms d'utilisateur et de base ci-dessous sont les valeurs par défaut de `.env.example`.

### PostgreSQL

```bash
# Shell interactif (quitter avec \q)
docker compose exec postgres psql -U mobility -d mobility

# Derniers snapshots : statut, compteurs de qualité, synchro Cassandra
docker compose exec postgres psql -U mobility -d mobility -c \
  "SELECT collected_at, status, vehicles_received, vehicles_valid, vehicles_rejected, vehicles_duplicates, vehicles_available, avg_battery_pct, cassandra_loaded, error_message FROM snapshots ORDER BY collected_at DESC LIMIT 5;"

# Nombre de véhicules (état courant) et complétude des champs
docker compose exec postgres psql -U mobility -d mobility -c \
  "SELECT count(*) AS vehicules, count(battery_pct) AS avec_batterie, count(range_km) AS avec_autonomie, count(*) FILTER (WHERE is_available) AS disponibles, count(*) FILTER (WHERE is_stale) AS perimes FROM vehicles;"

# Aperçu des véhicules
docker compose exec postgres psql -U mobility -d mobility -c \
  "SELECT bike_id, vehicle_type_id, lat, lon, battery_pct, range_km, is_available, last_reported FROM vehicles LIMIT 5;"

# Météo enregistrée
docker compose exec postgres psql -U mobility -d mobility -c \
  "SELECT * FROM weather_observations ORDER BY observed_at DESC LIMIT 5;"

# Snapshots pas encore historisés dans Cassandra (doit être 0 en fonctionnement normal)
docker compose exec postgres psql -U mobility -d mobility -c \
  "SELECT count(*) FROM snapshots WHERE status <> 'failed' AND NOT cassandra_loaded;"
```

À attendre : `vehicles` contient environ 5 000 lignes (une par véhicule, qui ne croît pas à chaque cycle), `snapshots` gagne une ligne par cycle.

### Cassandra

```bash
# Shell interactif (quitter avec exit)
docker compose exec cassandra1 cqlsh

# Tables créées
docker compose exec cassandra1 cqlsh -e "DESCRIBE KEYSPACE mobility;"

# KPI de flotte du jour (une ligne par snapshot)
docker compose exec cassandra1 cqlsh -e \
  "SELECT * FROM mobility.fleet_kpis_by_day WHERE snapshot_date = toDate(now()) LIMIT 5;"

# Météo du jour
docker compose exec cassandra1 cqlsh -e \
  "SELECT * FROM mobility.weather_by_day WHERE snapshot_date = toDate(now()) LIMIT 5;"

# Véhicules du snapshot de l'heure courante (remplacer la partition : date et heure UTC)
docker compose exec cassandra1 cqlsh -e \
  "SELECT snapshot_ts, bike_id, battery_pct, range_km, is_available FROM mobility.vehicle_snapshots_by_hour WHERE snapshot_hour = '2026-12-04T09' LIMIT 5;"

# Nombre de lignes dans une partition horaire (ciblé, donc sans avertissement)
docker compose exec cassandra1 cqlsh -e \
  "SELECT count(*) FROM mobility.vehicle_snapshots_by_hour WHERE snapshot_hour = '2026-12-04T09';"

# Historique d'un véhicule (prendre un bike_id affiché plus haut ; month = 'AAAA-MM' UTC)
docker compose exec cassandra1 cqlsh -e \
  "SELECT snapshot_ts, battery_pct, lat, lon, is_available FROM mobility.vehicle_history_by_bike WHERE bike_id = '<BIKE_ID>' AND month = '2026-12' LIMIT 10;"
```

Remarque : Cassandra exige la clé de partition dans le `WHERE`. Un `SELECT count(*)` sans clause fonctionne en développement mais affiche l'avertissement « Aggregation query used without partition key » (parcours complet, à éviter sur un gros volume).

### Contrôle croisé

Pour un snapshot donné, le nombre de véhicules doit être identique dans les deux bases :

```bash
# PostgreSQL : vehicles_valid du dernier snapshot
docker compose exec postgres psql -U mobility -d mobility -t -c \
  "SELECT vehicles_valid FROM snapshots WHERE status <> 'failed' ORDER BY collected_at DESC LIMIT 1;"

# Cassandra : lignes du même snapshot (adapter l'heure et le timestamp exact lu dans PostgreSQL)
docker compose exec cassandra1 cqlsh -e \
  "SELECT count(*) FROM mobility.vehicle_snapshots_by_hour WHERE snapshot_hour = '2026-12-04T09' AND snapshot_ts = '2026-12-04 09:37:35+0000';"
```

## 10. Limites et pistes

- Pas de rejeu automatique vers Cassandra (§7).
- Zone géographique non filtrée : un véhicule avec des coordonnées valides mais hors Paris est conservé.
- `docker-compose.yml` expose les ports 5432 et 9042 pour le développement ; à retirer pour un déploiement.
- Un seul datacenter : pas de tolérance à la perte d'un site entier (il faudrait un second datacenter et `NetworkTopologyStrategy` sur deux sites).
- Pas de rétention (TTL) sur Cassandra : à définir selon le volume (~1,4 M lignes/jour par table véhicule).
- Les identifiants de développement sont dans `.env`, ignoré par Git ; seul `.env.example` (valeurs factices) est versionné.
