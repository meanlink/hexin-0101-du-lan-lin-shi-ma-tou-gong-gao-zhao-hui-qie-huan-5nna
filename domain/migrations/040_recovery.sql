CREATE TABLE replica_rebuilds(
    repair TEXT PRIMARY KEY,
    deployment TEXT NOT NULL,
    route TEXT NOT NULL,
    watermark INTEGER NOT NULL CHECK(watermark >= 0),
    diagnosed_probe TEXT NOT NULL UNIQUE REFERENCES deploy_probes(probe),
    analysed_at INTEGER NOT NULL,
    recovered_rows INTEGER NOT NULL CHECK(recovered_rows >= 0),
    digest TEXT NOT NULL,
    FOREIGN KEY(deployment,route) REFERENCES subscriptions(deployment,route)
);
