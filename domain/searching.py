"""Passenger ferry search with current authority fencing and provenance."""
from collections import Counter
import math
import re
import unicodedata

from domain import switching, topology
from domain.topology import fail, phrase, ref, whole

FIELD_WEIGHTS = ((4.0, "title"), (3.2, "pier_name"), (2.2, "aliases"), (1.0, "description"))
MAX_WINDOW_SECONDS = 7 * 86400


def terms(value):
    clean = unicodedata.normalize("NFKC", value).casefold()
    result = []
    for text in re.findall(r"[\u3400-\u9fff]+|[^\W_]+", clean, flags=re.UNICODE):
        pieces = re.findall(r"[\u3400-\u9fff]+|[^\u3400-\u9fff]+", text)
        for part in pieces:
            if re.fullmatch(r"[\u3400-\u9fff]+", part):
                result.extend(part)
                result.extend(part[offset:offset+2] for offset in range(len(part) - 1))
            else:
                result.append(part)
    return result


def plan_time(body, reading_clock):
    planned = whole(body.get("sailing_at"), "sailing_at", 1, 4_000_000_000)
    if planned < reading_clock - 900 or planned >= reading_clock + MAX_WINDOW_SECONDS:
        fail("Only recent or next-week ferry departures can be searched", "outside_sailing_horizon", 409)
    return planned


def schedule_rows(conn, deployment, route, planned):
    return conn.execute("""
        SELECT r.*,p.name AS pier_name,p.aliases,h.state,h.sequence AS current_sequence
        FROM searchable_notices r JOIN ferry_piers p ON p.pier=r.pier
        JOIN notice_heads h ON h.route=r.route AND h.notice=r.notice
        WHERE r.deployment=? AND r.route=? AND r.starts<=? AND r.stops>?
        ORDER BY r.notice
    """, (deployment, route, planned, planned))


def relevance(items, query):
    index = set(query)
    prepared = []
    coverage = Counter()
    for row in items:
        weights = Counter()
        for weight, key in FIELD_WEIGHTS:
            counted = Counter(terms(row[key]))
            for token in index & counted.keys():
                weights[token] += weight * (1 + math.log(counted[token]))
        coverage.update(weights.keys())
        prepared.append((row, weights))
    count = len(prepared)
    output = []
    for row, weights in prepared:
        if not weights:
            continue
        score = sum(signal * math.log1p(count / coverage[token]) for token, signal in weights.items())
        match = len(weights) / len(index)
        output.append((row, score * (0.5 + match)))
    return sorted(output, key=lambda match: (-match[1], -match[0]["starts"], match[0]["notice"]))


def format_hit(row, score, source, route):
    return {"notice": row["notice"], "title": row["title"], "description": row["description"],
            "kind": row["kind"], "pier": row["pier"], "pier_name": row["pier_name"],
            "starts": row["starts"], "stops": row["stops"], "route": route,
            "source_deployment": source, "authority_sequence": row["applied_seq"], "score": round(score, 6)}


def terminal_safe(row):
    return row["state"] == "published" and row["applied_seq"] == row["current_sequence"]


def result_shell(allocation):
    supplied = allocation["chosen"]
    if supplied is None:
        return {"status": "source_unavailable", "source": None, "generation": allocation["generation"],
                "hits": [], "source_failures": {
                    position: allocation[position]["reasons"] for position in ("primary", "secondary")
                }}
    return {"status": allocation["mode"], "source": supplied, "generation": allocation["generation"],
            "hits": [],
            "source_failures": {"primary": allocation["primary"]["reasons"]} if allocation["mode"] == "failover" else {}}


def search(conn, body, role):
    route = ref(body.get("route"), "route")
    lookup = phrase(body.get("query"), "query", 120)
    queries = terms(lookup)
    if not queries:
        fail("Search query does not contain useful terms")
    timestamp = topology.now()
    planned = plan_time(body, timestamp)
    limit = whole(body.get("limit", 10), "limit", 1, 30)
    allocation = switching.allocation(conn, route, timestamp)
    result = result_shell(allocation)
    if result["source"] is None:
        return result
    deployment = result["source"]["deployment"]
    visible = []
    suppressed = 0
    for row in schedule_rows(conn, deployment, route, planned):
        if terminal_safe(row):
            visible.append(row)
        else:
            suppressed += 1
    result["sailing_at"] = planned
    result["current_authority_suppressions"] = suppressed
    result["hits"] = [format_hit(row, rank, deployment, route) for row, rank in relevance(visible, queries)[:limit]]
    return result


def verify_notice(conn, body, role):
    """Recheck a notice reference from a previous passenger search before boarding."""
    route = ref(body.get("route"), "route")
    notice = ref(body.get("notice"), "notice")
    observed_seq = whole(body.get("authority_sequence"), "authority_sequence", 1, 1_000_000)
    timestamp = topology.now()
    planned = plan_time(body, timestamp)
    allocation = switching.allocation(conn, route, timestamp)
    result = result_shell(allocation)
    result["checked_sequence"] = observed_seq
    if result["source"] is None:
        result.update({"boarding_current": False, "detail": "no_verified_source"})
        return result
    deployment = result["source"]["deployment"]
    for row in schedule_rows(conn, deployment, route, planned):
        if row["notice"] != notice:
            continue
        if terminal_safe(row) and row["applied_seq"] == observed_seq:
            result.update({"boarding_current": True, "detail": "current_boarding_notice",
                           "hits": [format_hit(row, 0, deployment, route)]})
            return result
        result.update({"boarding_current": False, "detail": "revoked_or_amended"})
        return result
    result.update({"boarding_current": False, "detail": "not_published_for_departure"})
    return result
