IF SCHEMA_ID(N'rl') IS NULL EXEC(N'CREATE SCHEMA rl');
GO
IF OBJECT_ID(N'rl.build', N'U') IS NULL
CREATE TABLE rl.build (
    build_id CHAR(64) NOT NULL PRIMARY KEY,
    manifest_sha256 CHAR(64) NOT NULL,
    review_count INT NOT NULL CHECK (review_count > 0),
    label_count INT NOT NULL CHECK (label_count > 0),
    loaded_at DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME()
);
IF OBJECT_ID(N'rl.review', N'U') IS NULL
CREATE TABLE rl.review (
    build_id CHAR(64) NOT NULL REFERENCES rl.build(build_id),
    review_id VARCHAR(67) COLLATE Latin1_General_100_BIN2 NOT NULL,
    split VARCHAR(5) COLLATE Latin1_General_100_BIN2 NOT NULL CHECK (split IN ('Train','Dev','Test')),
    comment NVARCHAR(MAX) NOT NULL CHECK (LEN(LTRIM(RTRIM(comment))) > 0),
    PRIMARY KEY (build_id, review_id)
);
IF OBJECT_ID(N'rl.label', N'U') IS NULL
CREATE TABLE rl.label (
    build_id CHAR(64) NOT NULL,
    review_id VARCHAR(67) COLLATE Latin1_General_100_BIN2 NOT NULL,
    aspect VARCHAR(16) COLLATE Latin1_General_100_BIN2 NOT NULL,
    sentiment VARCHAR(8) COLLATE Latin1_General_100_BIN2 NULL,
    label_position INT NOT NULL CHECK (label_position >= 0),
    PRIMARY KEY (build_id, review_id, aspect),
    UNIQUE (build_id, review_id, label_position),
    FOREIGN KEY (build_id, review_id) REFERENCES rl.review(build_id, review_id),
    CHECK (aspect IN ('BATTERY','CAMERA','DESIGN','FEATURES','GENERAL','PERFORMANCE',
                     'PRICE','SCREEN','SER&ACC','STORAGE','OTHERS')),
    CHECK ((aspect='OTHERS' AND sentiment IS NULL) OR
           (aspect<>'OTHERS' AND sentiment IS NOT NULL AND sentiment IN ('Positive','Neutral','Negative')))
);
GO
CREATE OR ALTER VIEW rl.aspect_counts AS
SELECT r.build_id, r.split, l.aspect, l.sentiment, COUNT_BIG(*) AS annotation_count
FROM rl.review r JOIN rl.label l ON l.build_id=r.build_id AND l.review_id=r.review_id
GROUP BY r.build_id, r.split, l.aspect, l.sentiment;
