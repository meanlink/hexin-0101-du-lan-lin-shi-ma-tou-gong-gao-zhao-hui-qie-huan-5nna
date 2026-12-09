"""Seed two independently populated notice deployments for a river crossing."""
from domain import topology
from domain.commands import OPERATIONS

ROUTE = "WHARF-LINK"
NORTH = "NORTH-EDGE"
EAST = "EAST-EDGE"
DOCK = "DOCK-17"
ANCHOR = "TEMP-17"
EVENT_TWO = "TIME-11"
EVENT_THREE = "ADVISE-04"
POLICY = {
    "route": ROUTE, "primary_source": NORTH, "secondary_source": EAST,
    "previous": 0, "max_seq_lag": 1, "max_age_lag": 120, "max_probe_age": 180, "max_probe_ms": 220,
}
PROBE = {"route": ROUTE, "elapsed_ms": 18, "reachable": True}
ASK = {"route": ROUTE, "query": "pickup floating willow floor"}


def run(conn, command, body, role="admin"):
    handler, allowed = OPERATIONS[command]
    if role not in allowed:
        topology.fail("Role cannot perform this action", "forbidden", 403)
    return handler(conn, body, role)


def deliver(conn, deployment, name, sequences=None, *, extras=()):
    feed = run(conn, "origin-feed", {"route": ROUTE})["feed"]
    rows = [item for item in feed if sequences is None or item["sequence"] in sequences]
    return run(conn, "deliver-segments", {"deployment": deployment, "route": ROUTE, "batch": name,
                                          "segments": [*rows, *extras]})


def poll(conn, deployment, label, **changes):
    return run(conn, "probe-deployment", {**PROBE, "deployment": deployment, "probe": label, **changes})


def seed(conn):
    seen = conn.execute("SELECT 1 FROM service_metadata WHERE name='demo:ferry-notices'").fetchone()
    if not seen:
        run(conn, "register-crossing", {"route": ROUTE, "public_name": "Willow Basin passenger crossing",
                                       "region": "BASIN"})
        run(conn, "register-pier", {"pier": DOCK, "region": "BASIN", "name": "Willow Floats",
                                   "aliases": "floating gantry east shed 柳湾 临时 码头"})
        starts = topology.now() - 3600
        common = {"route": ROUTE, "previous": 0, "pier": DOCK, "starts": starts, "stops": starts + 3 * 86400}
        for label, kind, title, description in [
            (ANCHOR, "temporary-terminal", "Floating Willow pickup floor",
             "Use the floating ramp beside the eastern bicycle gantry."),
            (EVENT_TWO, "boarding-window", "Boarding window delayed by tides",
             "Queue inside the willow pier fencing until the captain opens boarding."),
            (EVENT_THREE, "service-advisory", "Keep path clear by Willow",
             "Use the marked pickup lane and leave the emergency floor clear."),
        ]:
            run(conn, "publish-notice", {**common, "notice": label, "order": f"ISSUE-{label}", "kind": kind,
                                         "title": title, "description": description})
        for deployment, pop, label in (
            (NORTH, "BASIN-N", "River hydraulic room"), (EAST, "RIVER-E", "East harbour relay"),
        ):
            run(conn, "enroll-deployment", {"deployment": deployment, "pop": pop, "label": label})
            run(conn, "subscribe-crossing", {"deployment": deployment, "route": ROUTE})
        deliver(conn, NORTH, "N-BASE")
        deliver(conn, EAST, "E-BASE", {1, 3}, extras=({"sequence": 2, "stamp": "damaged-wire"},))
        poll(conn, NORTH, "N-READY")
        poll(conn, EAST, "E-GAPPED")
        run(conn, "set-route-policy", POLICY)
        conn.execute("INSERT INTO service_metadata VALUES('demo:ferry-notices','installed')")
    return {"route": ROUTE, "primary": NORTH, "secondary": EAST}


def demo(conn):
    sample = {**ASK, "sailing_at": topology.now() + 900}
    good = run(conn, "search-ferry-notices", sample, "viewer")
    dirty = run(conn, "delivery-docket", {"batch": "E-BASE"})
    poll(conn, NORTH, "N-OUT", reachable=False)
    unavailable = run(conn, "search-ferry-notices", sample, "viewer")
    repair = deliver(conn, EAST, "E-PATCH", {2})
    poll(conn, EAST, "E-READY")
    backup = run(conn, "search-ferry-notices", sample, "viewer")
    revoke = run(conn, "rescind-notice", {"route": ROUTE, "notice": ANCHOR, "order": "REVOKE-17", "previous": 1,
                                         "reason": "Temporary ramp removed during repair"})
    current = run(conn, "search-ferry-notices", sample, "viewer")
    deliver(conn, EAST, "E-RESCIND", {revoke["sequence"]})
    poll(conn, EAST, "E-ACTUAL")
    plan = run(conn, "review-cutover", {"route": ROUTE, "target": EAST, "generation": 1, "request": "PROMOTE-E"})
    promoted = run(conn, "confirm-cutover", {"request": plan["request"]})
    return {"primary": good, "dirty_batch": dirty, "failed_closed": unavailable, "filled_gap": repair,
            "backup": backup, "before_replication_after_rescind": current, "confirmed_cutover": promoted}
