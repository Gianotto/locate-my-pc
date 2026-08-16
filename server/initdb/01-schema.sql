CREATE TABLE IF NOT EXISTS tracks (
    id           BIGSERIAL PRIMARY KEY,
    received_at  TIMESTAMPTZ DEFAULT now(),
    ts           TIMESTAMPTZ,
    trigger      TEXT,
    hostname     TEXT,
    "user"       TEXT,
    battery      TEXT,
    public_ip    TEXT,
    isp          TEXT,
    local_ips    TEXT,
    wifi         TEXT,
    lat          DOUBLE PRECISION,
    lon          DOUBLE PRECISION,
    accuracy     INTEGER,
    source       TEXT,
    city         TEXT,
    region       TEXT,
    country      TEXT,
    raw          JSONB,
    photo        BYTEA
);
CREATE INDEX IF NOT EXISTS tracks_ts_idx ON tracks (ts DESC);
CREATE INDEX IF NOT EXISTS tracks_recv_idx ON tracks (received_at DESC);
