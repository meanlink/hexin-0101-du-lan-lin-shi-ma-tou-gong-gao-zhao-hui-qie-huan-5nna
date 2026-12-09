"""Repair a diagnosed corrupt projection from verified segments for one deployment."""
from hashlib import sha256
import json

from domain import mirrors, probes, topology
from domain.topology import fail, one, ref


def digest_projected(values):
    canonical = json.dumps(values, ensure_ascii=False, separators=(",", ":"))
    return sha256(canonical.encode()).hexdigest()


def reconstruct(conn, deployment, route, watermark):
    segments = conn.execute("""
        SELECT a.* FROM replica_segments s
        JOIN authority_events a ON a.route=s.route AND a.seq=s.seq
        WHERE s.deployment=? AND s.route=? AND s.seq<=? ORDER BY s.seq
    """, (deployment, route, watermark)).fetchall()
    if len(segments) != watermark or any(row["seq"] != index for index, row in enumerate(segments, 1)):
        fail("Committed marker no longer matches checksum-accepted source segments", "repair_gap", 409)
    conn.execute("DELETE FROM searchable_notices WHERE deployment=? AND route=?", (deployment, route))
    for item in segments:
        mirrors.copy_event(conn, deployment, item)
    rows = probes.replica_rows(conn, deployment, route)
    if rows != probes.authority_prefix(conn, route, watermark):
        fail("Reconstructed projection differs from the authority prefix", "repair_diverged", 409)
    return rows


def repair(conn, body, role):
    reference = ref(body.get("repair"), "repair")
    diagnosed = ref(body.get("diagnosed_probe"), "diagnosed_probe")
    deployment = ref(body.get("deployment"), "deployment")
    route = ref(body.get("route"), "route")
    existing = conn.execute("SELECT * FROM replica_rebuilds WHERE repair=?", (reference,)).fetchone()
    if existing:
        if (existing["diagnosed_probe"], existing["deployment"], existing["route"]) != (diagnosed, deployment, route):
            fail("Repair docket already belongs to a different investigation", "repair_reuse", 409)
        return dict(existing)
    partition = mirrors.subscription(conn, deployment, route)
    finding = probes.current(conn, deployment, route)
    if finding is None or finding["probe"] != diagnosed or finding["status"] != "degraded":
        fail("Current probe must diagnose a corrupt projection", "no_current_corruption", 409)
    if finding["verified_sequence"] != partition["committed"]:
        fail("Index has advanced since the damaged prefix was checked", "repair_watermark_moved", 409)
    rows = reconstruct(conn, deployment, route, partition["committed"])
    conn.execute("INSERT INTO replica_rebuilds VALUES(?,?,?,?,?,?,?,?)", (
        reference, deployment, route, partition["committed"], diagnosed, topology.now(), len(rows),
        digest_projected(rows),
    ))
    return repair_note(conn, body, role)


def repair_note(conn, body, role):
    reference = ref(body.get("repair"), "repair")
    return dict(one(conn, "SELECT * FROM replica_rebuilds WHERE repair=?", (reference,), "unknown_repair"))


def worklist(conn, body, role):
    route = ref(body.get("route"), "route")
    topology.route_row(conn, route)
    repaired = []
    pending = []
    for deployment, in conn.execute("SELECT deployment FROM subscriptions WHERE route=? ORDER BY deployment", (route,)):
        finding = probes.current(conn, deployment, route)
        if finding is None or finding["status"] != "degraded":
            continue
        item = conn.execute("""
            SELECT repair,watermark FROM replica_rebuilds WHERE diagnosed_probe=?
        """, (finding["probe"],)).fetchone()
        if item is None:
            pending.append({"deployment": deployment, "probe": finding["probe"],
                            "verified_sequence": finding["verified_sequence"]})
            continue
        repaired.append({"deployment": deployment, **dict(item)})
    return {"route": route, "repair_required": pending, "verification_required": repaired}
