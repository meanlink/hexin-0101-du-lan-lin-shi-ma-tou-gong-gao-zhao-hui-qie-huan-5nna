CREATE TABLE deployments(
    deployment TEXT PRIMARY KEY,
    pop TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL
);
CREATE TABLE subscriptions(
    deployment TEXT NOT NULL REFERENCES deployments(deployment),
    route TEXT NOT NULL REFERENCES ferry_routes(route),
    committed INTEGER NOT NULL CHECK(committed >= 0),
    seen_sequence INTEGER NOT NULL CHECK(seen_sequence >= committed),
    processed_at INTEGER,
    PRIMARY KEY(deployment,route)
);
CREATE TABLE replica_segments(
    deployment TEXT NOT NULL,
    route TEXT NOT NULL,
    seq INTEGER NOT NULL,
    arrived_at INTEGER NOT NULL,
    PRIMARY KEY(deployment,route,seq),
    FOREIGN KEY(deployment,route) REFERENCES subscriptions(deployment,route),
    FOREIGN KEY(route,seq) REFERENCES authority_events(route,seq)
);
CREATE TABLE searchable_notices(
    deployment TEXT NOT NULL,
    route TEXT NOT NULL,
    notice TEXT NOT NULL,
    applied_seq INTEGER NOT NULL,
    pier TEXT NOT NULL REFERENCES ferry_piers(pier),
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    starts INTEGER NOT NULL,
    stops INTEGER NOT NULL CHECK(stops > starts),
    PRIMARY KEY(deployment,route,notice),
    FOREIGN KEY(deployment,route) REFERENCES subscriptions(deployment,route),
    FOREIGN KEY(route,applied_seq) REFERENCES authority_events(route,seq)
);
CREATE INDEX searchable_boarding_time ON searchable_notices(deployment,route,starts,stops);
CREATE TABLE delivery_batches(
    batch TEXT PRIMARY KEY,
    deployment TEXT NOT NULL,
    route TEXT NOT NULL,
    digest TEXT NOT NULL,
    accepted INTEGER NOT NULL CHECK(accepted >= 0),
    rejection_detail TEXT NOT NULL,
    FOREIGN KEY(deployment,route) REFERENCES subscriptions(deployment,route)
);
