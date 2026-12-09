CREATE TABLE route_policies(
    route TEXT PRIMARY KEY REFERENCES ferry_routes(route),
    generation INTEGER NOT NULL CHECK(generation > 0),
    primary_source TEXT NOT NULL,
    secondary_source TEXT NOT NULL,
    max_seq_lag INTEGER NOT NULL CHECK(max_seq_lag >= 0),
    max_age_lag INTEGER NOT NULL CHECK(max_age_lag >= 0),
    max_probe_age INTEGER NOT NULL CHECK(max_probe_age > 0),
    max_probe_ms INTEGER NOT NULL CHECK(max_probe_ms > 0),
    CHECK(primary_source != secondary_source),
    FOREIGN KEY(primary_source,route) REFERENCES subscriptions(deployment,route),
    FOREIGN KEY(secondary_source,route) REFERENCES subscriptions(deployment,route)
);
CREATE TABLE cutover_orders(
    request TEXT PRIMARY KEY,
    route TEXT NOT NULL REFERENCES route_policies(route),
    target TEXT NOT NULL,
    observed_generation INTEGER NOT NULL,
    observed_watermark INTEGER NOT NULL,
    observed_probe TEXT NOT NULL REFERENCES deploy_probes(probe),
    authority_bookmark INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    applied_generation INTEGER,
    FOREIGN KEY(target,route) REFERENCES subscriptions(deployment,route)
);
