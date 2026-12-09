"""Verify deployment health against the materialized index and upstream prefix."""
from hashlib import sha256
import json

from domain import mirrors, topology
from domain.topology import fail, one, ref, whole

VISIBLE_FIELDS = ("pier", "kind", "title", "description", "starts", "stops")


def current(conn, deployment, route):
    return conn.execute("""
        SELECT * FROM deploy_probes WHERE deployment=? AND route=?
        ORDER BY checked_at DESC,rowid DESC LIMIT 1
    """, (deployment, route)).fetchone()


def replica_rows(conn, deployment, route):
    columns = ", ".join(VISIBLE_FIELDS)
    return [tuple(row) for row in conn.execute(
        f"SELECT notice,applied_seq,{columns} FROM searchable_notices WHERE deployment=? AND route=? ORDER BY notice",
        (deployment, route),
    )]


def authority_prefix(conn, route, watermark):
    events = conn.execute("""
        SELECT a.notice,a.seq,a.payload,a.action
        FROM authority_events a
        JOIN (SELECT notice,MAX(seq) AS max_seq FROM authority_events WHERE route=? AND seq<=? GROUP BY notice) recent
          ON a.notice=recent.notice AND a.seq=recent.max_seq
        WHERE a.route=? ORDER BY a.notice
    """, (route, watermark, route))
    expected = []
    for notice, seq, payload, action in events:
        if action == "publish":
            decoded = json.loads(payload)
            expected.append((notice, seq, *[decoded[key] for key in VISIBLE_FIELDS]))
    return expected


def issue(conn, body, role):
    probe = ref(body.get("probe"), "probe")
    deployment = ref(body.get("deployment"), "deployment")
    route = ref(body.get("route"), "route")
    elapsed = whole(body.get("elapsed_ms"), "elapsed_ms", 0, 60000)
    reachable = body.get("reachable")
    if type(reachable) is not bool:
        fail("reachable must be a Boolean observation")
    partition = mirrors.subscription(conn, deployment, route)
    prior = conn.execute("SELECT * FROM deploy_probes WHERE probe=?", (probe,)).fetchone()
    if prior:
        if (prior["deployment"], prior["route"], prior["elapsed_ms"], prior["status"] != "unreachable") != (
            deployment, route, elapsed, reachable
        ):
            fail("Probe identifier already has a different observation", "probe_reuse", 409)
        return dict(prior)
    if reachable:
        values = replica_rows(conn, deployment, route)
        stamp = sha256(json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        verified = values == authority_prefix(conn, route, partition["committed"])
        state, note = ("ok", "verified_prefix") if verified else ("degraded", "content_mismatch")
    else:
        state, note, stamp = "unreachable", "probe_failed", None
    conn.execute("INSERT INTO deploy_probes VALUES(?,?,?,?,?,?,?,?,?)", (
        probe, deployment, route, topology.now(), partition["committed"], elapsed, state, stamp, note,
    ))
    return dict(one(conn, "SELECT * FROM deploy_probes WHERE probe=?", (probe,), "unknown_probe"))


def lag_seconds(conn, route, committed, timestamp):
    first = conn.execute("SELECT created_at FROM authority_events WHERE route=? AND seq=?",
                         (route, committed + 1)).fetchone()
    return max(0, timestamp - first["created_at"]) if first else 0


def eligibility(conn, deployment, route, policy, timestamp):
    lag = mirrors.describe(conn, deployment, route)
    seconds = lag_seconds(conn, route, lag["committed"], timestamp)
    latest = current(conn, deployment, route)
    reasons = []
    if lag["pending_gap_count"]:
        reasons.append("sequence_gap")
    if lag["sequence_lag"] > policy["max_seq_lag"]:
        reasons.append("sequence_lag")
    if seconds > policy["max_age_lag"]:
        reasons.append("elapsed_lag")
    if latest is None:
        reasons.append("missing_probe")
    else:
        if latest["status"] != "ok":
            reasons.append(latest["note"])
        if timestamp - latest["checked_at"] >= policy["max_probe_age"] or latest["checked_at"] > timestamp:
            reasons.append("expired_probe")
        if latest["elapsed_ms"] > policy["max_probe_ms"]:
            reasons.append("slow_probe")
        if latest["verified_sequence"] != lag["committed"]:
            reasons.append("unverified_watermark")
    if lag["committed"] == 0 and lag["authority_high"] > 0:
        reasons.append("cold_replica")
    return {"eligible": not reasons, "deployment": deployment, "reasons": reasons,
            "sequence_watermark": lag["committed"], "authority_watermark": lag["authority_high"],
            "lag_seconds": seconds, "lag_sequences": lag["sequence_lag"],
            "probe": latest["probe"] if latest is not None else None}


def monitor(conn, body, role):
    deployment = ref(body.get("deployment"), "deployment")
    route = ref(body.get("route"), "route")
    local = mirrors.describe(conn, deployment, route)
    checks = conn.execute("""
        SELECT probe,checked_at,verified_sequence,status,elapsed_ms,note
        FROM deploy_probes WHERE deployment=? AND route=? ORDER BY checked_at DESC,rowid DESC LIMIT 10
    """, (deployment, route))
    return {"deployment": deployment, "watermark": local, "checks": [dict(row) for row in checks]}
