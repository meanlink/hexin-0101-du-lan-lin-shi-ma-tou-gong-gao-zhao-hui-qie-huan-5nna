"""Regional notice replicas with staged arrivals and contiguous committed watermarks."""
from hashlib import sha256
import json

from domain import topology
from domain.topology import fail, one, phrase, ref


def enroll(conn, body, role):
    deployment = ref(body.get("deployment"), "deployment")
    location = ref(body.get("pop"), "pop")
    display = phrase(body.get("label"), "label", 80)
    expected = deployment, location, display
    conn.execute("INSERT INTO deployments VALUES(?,?,?) ON CONFLICT(deployment) DO NOTHING", expected)
    item = one(conn, "SELECT * FROM deployments WHERE deployment=?", (deployment,), "unknown_deployment")
    if tuple(item) != expected:
        fail("Deployment reference is already pinned to another region", "deployment_conflict", 409)
    return dict(item)


def subscribe(conn, body, role):
    deployment = ref(body.get("deployment"), "deployment")
    route = ref(body.get("route"), "route")
    one(conn, "SELECT * FROM deployments WHERE deployment=?", (deployment,), "unknown_deployment")
    topology.route_row(conn, route)
    conn.execute("INSERT INTO subscriptions VALUES(?,?,0,0,NULL) ON CONFLICT DO NOTHING", (deployment, route))
    return subscription(conn, deployment, route)


def subscription(conn, deployment, route):
    return one(conn, "SELECT * FROM subscriptions WHERE deployment=? AND route=?", (deployment, route),
               "unsubscribed_route")


def resolve_segment(conn, route, candidate):
    if not isinstance(candidate, dict) or type(candidate.get("sequence")) is not int:
        return None, "sequence_shape"
    sequence = candidate["sequence"]
    if not 1 <= sequence <= 1_000_000:
        return None, "outside_sequence_range"
    official = conn.execute("SELECT digest FROM authority_events WHERE route=? AND seq=?", (route, sequence)).fetchone()
    if official is None:
        return None, "unknown_upstream_sequence"
    if official["digest"] != candidate.get("stamp"):
        return None, "stamp_mismatch"
    return sequence, None


def copy_event(conn, deployment, event):
    if event["action"] == "rescind":
        conn.execute("DELETE FROM searchable_notices WHERE deployment=? AND route=? AND notice=?",
                     (deployment, event["route"], event["notice"]))
        return
    payload = json.loads(event["payload"])
    conn.execute("""
        INSERT INTO searchable_notices VALUES(?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(deployment,route,notice) DO UPDATE SET
            applied_seq=excluded.applied_seq,pier=excluded.pier,kind=excluded.kind,title=excluded.title,
            description=excluded.description,starts=excluded.starts,stops=excluded.stops
    """, (deployment, event["route"], event["notice"], event["seq"], payload["pier"], payload["kind"],
          payload["title"], payload["description"], payload["starts"], payload["stops"]))


def advance(conn, deployment, route, prior, timestamp):
    seen = prior
    pending = conn.execute("""
        SELECT a.* FROM replica_segments r JOIN authority_events a ON a.route=r.route AND a.seq=r.seq
        WHERE r.deployment=? AND r.route=? AND r.seq>? ORDER BY r.seq
    """, (deployment, route, prior))
    for event in pending:
        if event["seq"] != seen + 1:
            break
        copy_event(conn, deployment, event)
        seen = event["seq"]
    if seen > prior:
        conn.execute("UPDATE subscriptions SET committed=?,processed_at=? WHERE deployment=? AND route=?",
                     (seen, timestamp, deployment, route))


def describe(conn, deployment, route):
    current = subscription(conn, deployment, route)
    first, last = current["committed"] + 1, current["seen_sequence"]
    seen = {row[0] for row in conn.execute("""
        SELECT seq FROM replica_segments WHERE deployment=? AND route=? AND seq BETWEEN ? AND ?
    """, (deployment, route, first, last))}
    missing = []
    for seq in range(first, last + 1):
        if seq not in seen:
            if missing and missing[-1][1] == seq - 1:
                missing[-1][1] = seq
            else:
                missing.append([seq, seq])
    authority = topology.route_row(conn, route)
    return {**dict(current), "sequence_lag": authority["high_seq"] - current["committed"],
            "pending_gap_count": sum(end - start + 1 for start, end in missing), "missing_ranges": missing,
            "authority_high": authority["high_seq"]}


def ingest(conn, body, role):
    batch = ref(body.get("batch"), "batch")
    deployment = ref(body.get("deployment"), "deployment")
    route = ref(body.get("route"), "route")
    state = subscription(conn, deployment, route)
    rows = body.get("segments")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        fail("A delivery batch must contain 1..100 segment attestations")
    fingerprint = sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    previous = conn.execute("SELECT * FROM delivery_batches WHERE batch=?", (batch,)).fetchone()
    if previous:
        if (previous["deployment"], previous["route"], previous["digest"]) != (deployment, route, fingerprint):
            fail("Delivery docket already carries different segments", "batch_reuse", 409)
        return delivery_report(conn, body, role)
    added, rejected, high = 0, [], state["seen_sequence"]
    timestamp = topology.now()
    for index, row in enumerate(rows, 1):
        seq, error = resolve_segment(conn, route, row)
        if error:
            rejected.append({"row": index, "reason": error})
            continue
        if seq - state["committed"] > 4096:
            rejected.append({"row": index, "reason": "too_far_ahead"})
            continue
        high = max(high, seq)
        inserted = conn.execute("INSERT INTO replica_segments VALUES(?,?,?,?) ON CONFLICT DO NOTHING",
                                (deployment, route, seq, timestamp)).rowcount
        added += inserted
    conn.execute("UPDATE subscriptions SET seen_sequence=? WHERE deployment=? AND route=?", (high, deployment, route))
    advance(conn, deployment, route, state["committed"], timestamp)
    conn.execute("INSERT INTO delivery_batches VALUES(?,?,?,?,?,?)",
                 (batch, deployment, route, fingerprint, added, json.dumps(rejected)))
    return delivery_report(conn, body, role)


def delivery_report(conn, body, role):
    batch = ref(body.get("batch"), "batch")
    saved = one(conn, "SELECT * FROM delivery_batches WHERE batch=?", (batch,), "unknown_delivery")
    return {"batch": batch, "accepted": saved["accepted"], "rejected": json.loads(saved["rejection_detail"]),
            "watermark": describe(conn, saved["deployment"], saved["route"])}


def watermarks(conn, body, role):
    route = ref(body.get("route"), "route")
    deployment = ref(body.get("deployment"), "deployment")
    return describe(conn, deployment, route)
