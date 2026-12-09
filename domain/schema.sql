CREATE TABLE ferry_routes(
    route TEXT PRIMARY KEY,
    public_name TEXT NOT NULL,
    region TEXT NOT NULL,
    high_seq INTEGER NOT NULL CHECK(high_seq >= 0)
);
CREATE TABLE ferry_piers(
    pier TEXT PRIMARY KEY,
    region TEXT NOT NULL,
    name TEXT NOT NULL,
    aliases TEXT NOT NULL
);
CREATE TABLE authority_events(
    route TEXT NOT NULL REFERENCES ferry_routes(route),
    seq INTEGER NOT NULL CHECK(seq > 0),
    notice TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('publish','rescind')),
    order_ref TEXT UNIQUE NOT NULL,
    payload TEXT NOT NULL,
    digest TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY(route,seq)
);
CREATE TABLE notice_heads(
    route TEXT NOT NULL,
    notice TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('published','rescinded')),
    PRIMARY KEY(route,notice),
    FOREIGN KEY(route,sequence) REFERENCES authority_events(route,seq)
);
