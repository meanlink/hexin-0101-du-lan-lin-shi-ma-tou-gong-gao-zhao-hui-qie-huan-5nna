CREATE TABLE deploy_probes(
    probe TEXT PRIMARY KEY,
    deployment TEXT NOT NULL,
    route TEXT NOT NULL,
    checked_at INTEGER NOT NULL,
    verified_sequence INTEGER NOT NULL,
    elapsed_ms INTEGER NOT NULL CHECK(elapsed_ms BETWEEN 0 AND 60000),
    status TEXT NOT NULL CHECK(status IN ('ok','degraded','unreachable')),
    digest TEXT,
    note TEXT NOT NULL,
    FOREIGN KEY(deployment,route) REFERENCES subscriptions(deployment,route),
    CHECK((status='unreachable' AND digest IS NULL) OR (status!='unreachable' AND digest IS NOT NULL))
);
CREATE INDEX probe_freshness ON deploy_probes(deployment,route,checked_at DESC);
