CREATE TABLE shift_reviews(
    review TEXT PRIMARY KEY,
    route TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    source_deployment TEXT,
    source_mode TEXT NOT NULL,
    notices INTEGER NOT NULL,
    coverage_complete INTEGER NOT NULL,
    missing_sequences INTEGER NOT NULL,
    report TEXT NOT NULL,
    FOREIGN KEY(route) REFERENCES ferry_routes(route)
);
