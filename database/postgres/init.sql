-- Schéma PostgreSQL : état courant + référentiel des collectes.
-- Exécuté automatiquement au premier démarrage du conteneur (docker-entrypoint-initdb.d).

-- Une ligne par collecte (succès, partielle ou échec) : journal d'exécution du pipeline.
CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id         UUID PRIMARY KEY,
    collected_at        TIMESTAMPTZ NOT NULL UNIQUE,
    status              TEXT NOT NULL CHECK (status IN ('success', 'partial', 'failed')),
    vehicles_received   INTEGER NOT NULL DEFAULT 0,
    vehicles_valid      INTEGER NOT NULL DEFAULT 0,
    vehicles_rejected   INTEGER NOT NULL DEFAULT 0,
    vehicles_duplicates INTEGER NOT NULL DEFAULT 0,
    vehicles_available  INTEGER NOT NULL DEFAULT 0,
    vehicles_critical   INTEGER NOT NULL DEFAULT 0,
    avg_battery_pct     REAL,
    cassandra_loaded    BOOLEAN NOT NULL DEFAULT FALSE,
    error_message       TEXT
);

-- État courant : une ligne par véhicule, mise à jour (upsert) à chaque snapshot réussi.
-- "Parc actuel" = lignes dont last_snapshot_id est le dernier snapshot non échoué.
CREATE TABLE IF NOT EXISTS vehicles (
    bike_id          TEXT PRIMARY KEY,
    vehicle_type_id  TEXT,
    lat              DOUBLE PRECISION NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lon              DOUBLE PRECISION NOT NULL CHECK (lon BETWEEN -180 AND 180),
    battery_pct      REAL CHECK (battery_pct BETWEEN 0 AND 100),
    range_km         REAL CHECK (range_km >= 0),
    is_disabled      BOOLEAN,
    is_reserved      BOOLEAN,
    is_available     BOOLEAN NOT NULL,
    is_stale         BOOLEAN NOT NULL,
    last_reported    TIMESTAMPTZ,
    last_snapshot_id UUID NOT NULL REFERENCES snapshots (snapshot_id),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_vehicles_last_snapshot ON vehicles (last_snapshot_id);
CREATE INDEX IF NOT EXISTS idx_vehicles_available ON vehicles (is_available);

-- Météo associée à chaque snapshot (0 ou 1 ligne par snapshot).
CREATE TABLE IF NOT EXISTS weather_observations (
    snapshot_id      UUID PRIMARY KEY REFERENCES snapshots (snapshot_id),
    observed_at      TIMESTAMPTZ NOT NULL,
    latitude         DOUBLE PRECISION NOT NULL,
    longitude        DOUBLE PRECISION NOT NULL,
    temperature_c    REAL NOT NULL,
    humidity_pct     REAL NOT NULL CHECK (humidity_pct BETWEEN 0 AND 100),
    precipitation_mm REAL NOT NULL CHECK (precipitation_mm >= 0),
    wind_speed_kmh   REAL NOT NULL CHECK (wind_speed_kmh >= 0)
);
