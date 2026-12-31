-- Batch predictions from registered models, kept apart from the source annotations.
CREATE SCHEMA ml;

CREATE TABLE ml.model_version (
    model_id TEXT PRIMARY KEY CHECK (model_id ~ '^[0-9a-f]{64}$'),
    manifest_sha256 TEXT NOT NULL,
    serving_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL REFERENCES core.dataset_snapshot(snapshot_id),
    registered_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- One row per scored split. The payload hash makes a rerun comparable, not appendable.
CREATE TABLE ml.prediction_run (
    model_id TEXT NOT NULL REFERENCES ml.model_version(model_id),
    split TEXT NOT NULL CHECK (split IN ('Train','Dev','Test')),
    review_count INTEGER NOT NULL CHECK (review_count > 0),
    payload_sha256 TEXT NOT NULL,
    scored_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (model_id, split)
);

CREATE TABLE ml.prediction (
    model_id TEXT NOT NULL REFERENCES ml.model_version(model_id),
    review_id TEXT NOT NULL REFERENCES core.benchmark_review(review_id),
    aspect TEXT NOT NULL REFERENCES core.aspect(aspect),
    probability DOUBLE PRECISION NOT NULL CHECK (probability BETWEEN 0 AND 1),
    present BOOLEAN NOT NULL,
    sentiment TEXT,
    PRIMARY KEY (model_id, review_id, aspect),
    -- Same contract as annotations: sentiment exists only for a present, non-OTHERS aspect.
    CHECK (CASE WHEN present AND aspect <> 'OTHERS'
                THEN sentiment IS NOT NULL AND sentiment IN ('Positive','Neutral','Negative')
                ELSE sentiment IS NULL END)
);
CREATE INDEX prediction_review ON ml.prediction(review_id, aspect);

-- Aspect quality computed in SQL, independently of the Python evaluator.
CREATE VIEW mart.model_aspect_quality AS
WITH outcome AS (
    SELECT p.model_id, r.snapshot_id, r.split, p.aspect,
           COUNT(*) FILTER (WHERE p.present AND l.review_id IS NOT NULL) AS tp,
           COUNT(*) FILTER (WHERE p.present AND l.review_id IS NULL) AS fp,
           COUNT(*) FILTER (WHERE NOT p.present AND l.review_id IS NOT NULL) AS fn,
           COUNT(*) FILTER (WHERE p.present AND p.sentiment = l.sentiment) AS strict_tp
    FROM ml.prediction p
    JOIN core.benchmark_review r ON r.review_id = p.review_id
    LEFT JOIN core.benchmark_label l ON l.review_id = p.review_id AND l.aspect = p.aspect
    GROUP BY p.model_id, r.snapshot_id, r.split, p.aspect
)
SELECT model_id, snapshot_id, split, aspect, tp, fp, fn, strict_tp,
       2.0 * tp / NULLIF(2 * tp + fp + fn, 0) AS detection_f1,
       CASE WHEN aspect <> 'OTHERS'
            THEN 2.0 * strict_tp / NULLIF(2 * tp + fp + fn, 0) END AS strict_f1
FROM outcome;
