CREATE SCHEMA IF NOT EXISTS ops;
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS mart;
CREATE SCHEMA IF NOT EXISTS sim;

CREATE TABLE IF NOT EXISTS ops.schema_migrations (
    version INTEGER PRIMARY KEY,
    checksum TEXT NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE core.aspect (
    aspect TEXT PRIMARY KEY,
    has_sentiment BOOLEAN NOT NULL
);
INSERT INTO core.aspect VALUES
 ('BATTERY',true),('CAMERA',true),('DESIGN',true),('FEATURES',true),
 ('GENERAL',true),('PERFORMANCE',true),('PRICE',true),('SCREEN',true),
 ('SER&ACC',true),('STORAGE',true),('OTHERS',false);

CREATE TABLE core.dataset_snapshot (
    snapshot_id TEXT PRIMARY KEY,
    representation_sha256 TEXT NOT NULL,
    review_count INTEGER NOT NULL CHECK (review_count >= 0),
    label_count INTEGER NOT NULL CHECK (label_count >= 0),
    registered_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE core.benchmark_review (
    review_id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL REFERENCES core.dataset_snapshot(snapshot_id),
    split TEXT NOT NULL CHECK (split IN ('Train','Dev','Test')),
    source_index TEXT NOT NULL,
    source_record_number INTEGER NOT NULL CHECK (source_record_number > 0),
    source_file TEXT NOT NULL,
    source_file_sha256 TEXT NOT NULL,
    comment TEXT NOT NULL CHECK (length(btrim(comment)) > 0),
    content_sha256 TEXT NOT NULL,
    n_star INTEGER NOT NULL CHECK (n_star BETWEEN 1 AND 5),
    date_time_raw TEXT NOT NULL,
    label_raw TEXT NOT NULL,
    UNIQUE (snapshot_id, split, source_index),
    UNIQUE (snapshot_id, split, source_record_number)
);
CREATE TABLE core.benchmark_label (
    review_id TEXT NOT NULL REFERENCES core.benchmark_review(review_id),
    aspect TEXT NOT NULL REFERENCES core.aspect(aspect),
    sentiment TEXT,
    label_position INTEGER NOT NULL CHECK (label_position >= 0),
    PRIMARY KEY (review_id, aspect),
    UNIQUE (review_id, label_position),
    CHECK ((aspect = 'OTHERS' AND sentiment IS NULL) OR
           (aspect <> 'OTHERS' AND sentiment IS NOT NULL AND sentiment IN ('Positive','Neutral','Negative')))
);
CREATE INDEX benchmark_review_snapshot_split ON core.benchmark_review(snapshot_id, split);
CREATE INDEX benchmark_label_aspect_sentiment ON core.benchmark_label(aspect, sentiment, review_id);
CREATE TABLE ops.snapshot_load (
    ingestion_build_id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL REFERENCES core.dataset_snapshot(snapshot_id),
    ingestion_manifest_sha256 TEXT NOT NULL,
    loaded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE VIEW mart.aspect_sentiment_counts AS
SELECT r.snapshot_id, r.split, l.aspect, l.sentiment, COUNT(*) AS annotation_count
FROM core.benchmark_review r JOIN core.benchmark_label l USING (review_id)
GROUP BY r.snapshot_id, r.split, l.aspect, l.sentiment;

CREATE VIEW mart.aspect_support AS
WITH denominator AS (
 SELECT snapshot_id, split, COUNT(*) AS review_count
 FROM core.benchmark_review GROUP BY snapshot_id, split
)
SELECT r.snapshot_id, r.split, l.aspect, COUNT(*) AS support,
       d.review_count AS total_reviews,
       ROUND(100.0 * COUNT(*) / NULLIF(d.review_count,0), 6) AS review_percentage
FROM core.benchmark_review r JOIN core.benchmark_label l USING (review_id)
JOIN denominator d ON d.snapshot_id=r.snapshot_id AND d.split=r.split
GROUP BY r.snapshot_id,r.split,l.aspect,d.review_count;

CREATE VIEW mart.review_evidence AS
SELECT r.snapshot_id,r.review_id,r.split,r.source_file,r.source_index,r.comment,
       r.n_star,r.date_time_raw,l.aspect,l.sentiment,'dataset_annotation'::TEXT AS label_origin
FROM core.benchmark_review r JOIN core.benchmark_label l USING(review_id);

-- Synthetic incremental contract is isolated from benchmark tables and marts.
CREATE TABLE sim.source (
    source_id TEXT PRIMARY KEY,
    source_kind TEXT NOT NULL DEFAULT 'synthetic' CHECK (source_kind='synthetic')
);
CREATE TABLE sim.batch (
    source_id TEXT NOT NULL REFERENCES sim.source(source_id),
    batch_id TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    source_records INTEGER NOT NULL CHECK (source_records >= 0),
    result JSONB NOT NULL,
    committed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(source_id,batch_id)
);
CREATE TABLE sim.review_current (
    source_id TEXT NOT NULL REFERENCES sim.source(source_id),
    source_review_id TEXT NOT NULL,
    source_version BIGINT NOT NULL CHECK (source_version > 0),
    comment TEXT NOT NULL CHECK (length(btrim(comment)) > 0),
    n_star INTEGER NOT NULL CHECK (n_star BETWEEN 1 AND 5),
    is_deleted BOOLEAN NOT NULL DEFAULT false,
    payload_sha256 TEXT NOT NULL,
    last_event_id TEXT NOT NULL,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(source_id,source_review_id)
);
CREATE TABLE sim.review_history (
    source_id TEXT NOT NULL REFERENCES sim.source(source_id),
    source_review_id TEXT NOT NULL,
    source_version BIGINT NOT NULL CHECK (source_version > 0),
    payload_sha256 TEXT NOT NULL,
    payload JSONB NOT NULL,
    PRIMARY KEY(source_id,source_review_id,source_version)
);
CREATE TABLE sim.event_ledger (
    source_id TEXT NOT NULL REFERENCES sim.source(source_id),
    event_id TEXT NOT NULL,
    event_sequence BIGINT NOT NULL CHECK(event_sequence > 0),
    payload_sha256 TEXT NOT NULL,
    payload JSONB NOT NULL,
    disposition TEXT NOT NULL CHECK(disposition IN ('inserted','updated','stale','unchanged')),
    PRIMARY KEY(source_id,event_id),
    UNIQUE(source_id,event_sequence)
);
CREATE TABLE sim.quarantine (
    source_id TEXT NOT NULL REFERENCES sim.source(source_id),
    batch_id TEXT NOT NULL,
    record_number INTEGER NOT NULL CHECK(record_number > 0),
    reason TEXT NOT NULL,
    payload JSONB NOT NULL,
    PRIMARY KEY(source_id,batch_id,record_number)
);
CREATE TABLE sim.watermark (
    source_id TEXT PRIMARY KEY REFERENCES sim.source(source_id),
    max_committed_event_sequence BIGINT NOT NULL CHECK(max_committed_event_sequence > 0),
    changed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
