-- Schéma Cassandra : historisation des snapshots (modélisé par requête).
-- Appliqué de façon idempotente par le pipeline au démarrage.
-- Cluster de 3 nœuds, un datacenter ("datacenter1", nom par défaut de l'image) :
-- NetworkTopologyStrategy avec RF = 3 -> chaque donnée est copiée sur les 3 nœuds.
-- Avec LOCAL_QUORUM (2 réplicas sur 3), le service survit à la perte d'un nœud.
CREATE KEYSPACE IF NOT EXISTS {keyspace}
  WITH replication = {'class': 'NetworkTopologyStrategy', 'datacenter1': 3};

-- Q1 : "tous les véhicules d'un snapshot / d'une plage de temps".
-- Partition = heure (borne la taille : ~N véhicules x 12 snapshots/h).
CREATE TABLE IF NOT EXISTS {keyspace}.vehicle_snapshots_by_hour (
    snapshot_hour   text,        -- 'YYYY-MM-DDTHH' (UTC)
    snapshot_ts     timestamp,
    bike_id         text,
    vehicle_type_id text,
    lat             double,
    lon             double,
    battery_pct     float,
    range_km        float,
    is_disabled     boolean,
    is_reserved     boolean,
    is_available    boolean,
    last_reported   timestamp,
    PRIMARY KEY ((snapshot_hour), snapshot_ts, bike_id)
) WITH CLUSTERING ORDER BY (snapshot_ts DESC, bike_id ASC);

-- Q2 : "historique d'un véhicule" (batterie, position, état dans le temps).
-- Partition = (véhicule, mois) pour éviter des partitions non bornées.
CREATE TABLE IF NOT EXISTS {keyspace}.vehicle_history_by_bike (
    bike_id       text,
    month         text,          -- 'YYYY-MM' (UTC)
    snapshot_ts   timestamp,
    lat           double,
    lon           double,
    battery_pct   float,
    range_km      float,
    is_available  boolean,
    PRIMARY KEY ((bike_id, month), snapshot_ts)
) WITH CLUSTERING ORDER BY (snapshot_ts DESC);

-- Q3 : "séries temporelles des KPI de flotte" (une ligne par snapshot).
CREATE TABLE IF NOT EXISTS {keyspace}.fleet_kpis_by_day (
    snapshot_date      date,
    snapshot_ts        timestamp,
    vehicles_valid     int,
    vehicles_available int,
    vehicles_critical  int,         -- batterie < seuil critique (20 %)
    avg_battery_pct    float,
    PRIMARY KEY ((snapshot_date), snapshot_ts)
) WITH CLUSTERING ORDER BY (snapshot_ts DESC);

-- Q4 : "météo au fil du temps".
CREATE TABLE IF NOT EXISTS {keyspace}.weather_by_day (
    snapshot_date    date,
    snapshot_ts      timestamp,
    observed_at      timestamp,
    temperature_c    float,
    humidity_pct     float,
    precipitation_mm float,
    wind_speed_kmh   float,
    PRIMARY KEY ((snapshot_date), snapshot_ts)
) WITH CLUSTERING ORDER BY (snapshot_ts DESC);
