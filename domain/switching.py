"""Route failover policy and compare-and-swap operator cutover orders."""
from domain import mirrors, probes, topology
from domain.topology import fail, one, ref, whole

SWITCH_LEASE = 90


def policy(conn, route):
    return one(conn, "SELECT * FROM route_policies WHERE route=?", (route,), "route_policy_missing")


def configure(conn, body, role):
    route = ref(body.get("route"), "route")
    primary = ref(body.get("primary_source"), "primary_source")
    secondary = ref(body.get("secondary_source"), "secondary_source")
    if primary == secondary:
        fail("Primary and secondary must be separate deployments")
    for deployment in (primary, secondary):
        mirrors.subscription(conn, deployment, route)
    previous = whole(body.get("previous"), "previous", 0, 1_000_000)
    retention = (
        whole(body.get("max_seq_lag"), "max_seq_lag", 0, 30),
        whole(body.get("max_age_lag"), "max_age_lag", 0, 3600),
        whole(body.get("max_probe_age"), "max_probe_age", 10, 86400),
        whole(body.get("max_probe_ms"), "max_probe_ms", 10, 10000),
    )
    present = conn.execute("SELECT * FROM route_policies WHERE route=?", (route,)).fetchone()
    if (present["generation"] if present else 0) != previous:
        fail("Routing policy changed before save", "stale_policy", 409)
    if present and (primary, secondary) != (present["primary_source"], present["secondary_source"]):
        fail("Source promotion requires a verified cutover order", "promotion_requires_order", 409)
    conn.execute("""
        INSERT INTO route_policies VALUES(?,?,?,?,?,?,?,?)
        ON CONFLICT(route) DO UPDATE SET generation=excluded.generation,max_seq_lag=excluded.max_seq_lag,
          max_age_lag=excluded.max_age_lag,max_probe_age=excluded.max_probe_age,max_probe_ms=excluded.max_probe_ms
    """, (route, previous + 1, primary, secondary, *retention))
    return dict(policy(conn, route))


def allocation(conn, route, timestamp):
    current = policy(conn, route)
    primary = probes.eligibility(conn, current["primary_source"], route, current, timestamp)
    secondary = probes.eligibility(conn, current["secondary_source"], route, current, timestamp)
    if primary["eligible"]:
        pick, selected = "primary", primary
    elif secondary["eligible"]:
        pick, selected = "failover", secondary
    else:
        pick, selected = "unavailable", None
    return {"route": route, "mode": pick, "chosen": selected, "primary": primary, "secondary": secondary,
            "generation": current["generation"]}


def routing(conn, body, role):
    route = ref(body.get("route"), "route")
    return allocation(conn, route, topology.now())


def slip(conn, body, role):
    ref(body.get("request"), "request")
    pending = order(conn, body, role)
    if pending["applied_generation"] is not None:
        return {**pending, "state": "applied"}
    current = policy(conn, pending["route"])
    timestamp = topology.now()
    state = "open"
    if timestamp >= pending["expires_at"]:
        state = "expired"
    elif current["generation"] != pending["observed_generation"]:
        state = "superseded"
    else:
        verified = probes.eligibility(conn, pending["target"], pending["route"], current, timestamp)
        if (verified["sequence_watermark"], verified["probe"], verified["authority_watermark"]) != (
            pending["observed_watermark"], pending["observed_probe"], pending["authority_bookmark"]
        ):
            state = "void_changed_provenance"
    return {**pending, "state": state, "remaining_seconds": max(0, pending["expires_at"] - timestamp)}


def propose(conn, body, role):
    route = ref(body.get("route"), "route")
    request = ref(body.get("request"), "request")
    target = ref(body.get("target"), "target")
    expected = whole(body.get("generation"), "generation", 1, 1_000_000)
    existing = conn.execute("SELECT * FROM cutover_orders WHERE request=?", (request,)).fetchone()
    if existing:
        if (existing["route"], existing["target"], existing["observed_generation"]) != (route, target, expected):
            fail("Cutover order was previously assigned to another review", "cutover_reuse", 409)
        # A confirmed slip is immutable history; retrying it returns the same
        # receipt and never opens another docket.
        if existing["applied_generation"] is not None:
            return dict(existing)
        timestamp = topology.now()
        rules = policy(conn, route)
        if timestamp >= existing["expires_at"]:
            fail("Cutover order expired before confirmation; submit a fresh review slip", "cutover_expired", 409)
        if rules["generation"] != existing["observed_generation"]:
            fail("Routing policy changed after cutover review", "stale_policy", 409)
        verified = probes.eligibility(conn, target, route, rules, timestamp)
        if not verified["eligible"]:
            fail("Destination has become unsafe since cutover review", "unsafe_target", 409)
        if (verified["sequence_watermark"], verified["probe"], verified["authority_watermark"]) != (
            existing["observed_watermark"], existing["observed_probe"], existing["authority_bookmark"]
        ):
            fail("Watermark or rescission changed after review; the unconfirmed slip is void", "changed_provenance", 409)
        return dict(existing)
    rules = policy(conn, route)
    if rules["generation"] != expected:
        fail("Operator observed a superseded routing generation", "stale_policy", 409)
    if target != rules["secondary_source"]:
        fail("Only the established secondary can be promoted", "not_secondary", 409)
    timestamp = topology.now()
    verification = probes.eligibility(conn, target, route, rules, timestamp)
    if not verification["eligible"]:
        fail(f"Promotion candidate lacks safe provenance: {', '.join(verification['reasons'])}", "unsafe_target", 409)
    if verification["lag_sequences"]:
        fail("Explicit promotion must catch up to the exact authority watermark", "promotion_lag", 409)
    conn.execute("INSERT INTO cutover_orders VALUES(?,?,?,?,?,?,?,?,NULL)", (
        request, route, target, rules["generation"], verification["sequence_watermark"],
        verification["probe"], verification["authority_watermark"], timestamp + SWITCH_LEASE,
    ))
    return order(conn, body, role)


def order(conn, body, role):
    request = ref(body.get("request"), "request")
    return dict(one(conn, "SELECT * FROM cutover_orders WHERE request=?", (request,), "unknown_cutover"))


def promote(conn, body, role):
    pending = order(conn, body, role)
    if pending["applied_generation"] is not None:
        return pending
    route, target = pending["route"], pending["target"]
    rules = policy(conn, route)
    timestamp = topology.now()
    if timestamp >= pending["expires_at"]:
        fail("Cutover order expired before confirmation", "cutover_expired", 409)
    if rules["generation"] != pending["observed_generation"]:
        fail("Routing policy changed after cutover review", "stale_policy", 409)
    verified = probes.eligibility(conn, target, route, rules, timestamp)
    if not verified["eligible"]:
        fail("Destination has become unsafe since cutover review", "unsafe_target", 409)
    if (verified["sequence_watermark"], verified["probe"], verified["authority_watermark"]) != (
        pending["observed_watermark"], pending["observed_probe"], pending["authority_bookmark"]
    ):
        fail("Source watermark or health evidence changed; repeat the review", "changed_provenance", 409)
    generation = rules["generation"] + 1
    conn.execute("UPDATE route_policies SET primary_source=?,secondary_source=?,generation=? WHERE route=?",
                 (target, rules["primary_source"], generation, route))
    conn.execute("UPDATE cutover_orders SET applied_generation=? WHERE request=?", (generation, pending["request"]))
    return order(conn, body, role)
