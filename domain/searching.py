"""Passenger ferry search with current authority fencing and provenance."""
from collections import Counter
from functools import lru_cache
from hashlib import sha256
import json
import math
import re
import unicodedata

from domain import mirrors, switching, topology
from domain.topology import fail, phrase, ref, whole

FIELD_WEIGHTS = ((4.0, "title"), (3.2, "pier_name"), (2.2, "aliases"), (1.0, "description"))
MAX_WINDOW_SECONDS = 7 * 86400
_CJK = r"㐀-鿿"
_CJK_GAP = re.compile(rf"(?<=[{_CJK}])\s+(?=[{_CJK}])")


def _terms(value):
    clean = unicodedata.normalize("NFKC", value).casefold()
    # A clipped Chinese wharf nickname must tokenize the same whether the
    # caller or the registry inserted extra spaces between its characters.
    # Otherwise the same nickname ranks differently and can drop notices.
    clean = _CJK_GAP.sub("", clean)
    result = []
    for text in re.findall(rf"[{_CJK}]+|[^\W_]+", clean, flags=re.UNICODE):
        pieces = re.findall(rf"[{_CJK}]+|[^{_CJK}]+", text)
        for part in pieces:
            if re.fullmatch(rf"[{_CJK}]+", part):
                result.extend(part)
                result.extend(part[offset:offset+2] for offset in range(len(part) - 1))
            else:
                result.append(part)
    return tuple(result)


@lru_cache(maxsize=65536)
def _cached_tokens(value):
    return _terms(value)


@lru_cache(maxsize=65536)
def _cached_counts(value):
    return Counter(_cached_tokens(value))


def terms(value):
    return list(_cached_tokens(value))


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


class ScoringIndex:
    """Per-field token counts for one visible row set, reused across many queries."""

    def __init__(self, items):
        self.items = items
        self.counts = [[(weight, _cached_counts(row[key])) for weight, key in FIELD_WEIGHTS] for row in items]
        self.total = len(items)

    def rank(self, query):
        index = set(query)
        coverage = {}
        for fields in self.counts:
            tokens = set()
            for _, counted in fields:
                tokens.update(index.intersection(counted))
            for token in tokens:
                coverage[token] = coverage.get(token, 0) + 1
        output = []
        for row, fields in zip(self.items, self.counts):
            weights = {}
            for weight, counted in fields:
                for token in index.intersection(counted):
                    weights[token] = weights.get(token, 0.0) + weight * (1 + math.log(counted[token]))
            if not weights:
                continue
            score = sum(signal * math.log1p(self.total / coverage[token]) for token, signal in weights.items())
            output.append((row, score * (0.5 + len(weights) / len(index))))
        return sorted(output, key=lambda match: (-match[1], -match[0]["starts"], match[0]["notice"]))


def relevance(items, query):
    return ScoringIndex(items).rank(query)


def format_hit(row, score, source, route):
    return {"notice": row["notice"], "title": row["title"], "description": row["description"],
            "kind": row["kind"], "pier": row["pier"], "pier_name": row["pier_name"],
            "starts": row["starts"], "stops": row["stops"], "route": route,
            "source_deployment": source, "authority_sequence": row["applied_seq"], "score": round(score, 6)}


def terminal_safe(row):
    return row["state"] == "published" and row["applied_seq"] == row["current_sequence"]


def unavailable_shell(allocation):
    return {"status": "source_unavailable", "source": None, "generation": allocation["generation"],
            "hits": [], "source_failures": {
                position: allocation[position]["reasons"] for position in ("primary", "secondary")
            }}


def _merge(ranges):
    merged = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def coverage(conn, route, deployment, supplied):
    """Describe how much of the authority's latest state the serving replica holds."""
    lag = mirrors.describe(conn, deployment, route)
    authority = lag["authority_high"]
    source = supplied["sequence_watermark"]
    gaps = [list(range_) for range_ in lag["missing_ranges"]]
    if source < authority:
        gaps.append([source + 1, authority])
    missing = _merge(gaps)
    count = sum(end - start + 1 for start, end in missing)
    return {"complete": count == 0, "authority_watermark": authority,
            "source_watermark": source, "missing_sequences": count,
            "missing_ranges": missing}


def result_shell(conn, route, allocation):
    supplied = allocation["chosen"]
    if supplied is None:
        return unavailable_shell(allocation)
    result = {"status": allocation["mode"], "source": supplied, "generation": allocation["generation"],
              "hits": [], "source_failures": {}}
    if allocation["mode"] == "failover":
        result["source_failures"] = {"primary": allocation["primary"]["reasons"]}
    result["coverage"] = coverage(conn, route, supplied["deployment"], supplied)
    return result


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
    result = result_shell(conn, route, allocation)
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


def _queries(body):
    raw = body.get("queries")
    if not isinstance(raw, list) or not 1 <= len(raw) <= 200:
        fail("queries must be an array of 1..200 search texts")
    parsed = []
    for item in raw:
        text = phrase(item, "queries", 120)
        tokens = terms(text)
        if not tokens:
            fail("Every shift query must contain useful terms")
        parsed.append((text, tokens))
    return parsed


def shift_review(conn, body, role):
    """Batch audit one shift's queries against the currently authoritative source.

    Every query is answered by the one source that is eligible right now, so the
    console can state which deployment supplied which answer. The frozen report
    is stored under the review reference; repeating it with the same body returns
    the stored receipt without re-querying or issuing a second docket.
    """
    review = ref(body.get("review"), "review")
    route = ref(body.get("route"), "route")
    queries = _queries(body)
    timestamp = topology.now()
    planned = plan_time(body, timestamp)
    limit = whole(body.get("limit", 3), "limit", 1, 30)
    digest = sha256(json.dumps({"route": route, "sailing_at": planned, "queries": [t for t, _ in queries]},
                               ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    prior = conn.execute("SELECT * FROM shift_reviews WHERE review=?", (review,)).fetchone()
    if prior:
        if prior["request_digest"] != digest:
            fail("Shift review reference was used for a different query set", "shift_review_reuse", 409)
        return json.loads(prior["report"])
    allocation = switching.allocation(conn, route, timestamp)
    shell = result_shell(conn, route, allocation)
    if shell["source"] is None:
        fail("No source can answer the shift review: " + ", ".join(
            reason for side in ("primary", "secondary") for reason in shell["source_failures"].get(side, [])),
            "source_unavailable", 409)
    deployment = shell["source"]["deployment"]
    visible = [row for row in schedule_rows(conn, deployment, route, planned) if terminal_safe(row)]
    index = ScoringIndex(visible)
    answers = []
    for text, tokens in queries:
        hits = index.rank(tokens)[:limit]
        answers.append({"query": text, "notices": [
            {"notice": row["notice"], "authority_sequence": row["applied_seq"], "title": row["title"],
             "score": round(score, 6)} for row, score in hits
        ]})
    report = {"review": review, "route": route, "sailing_at": planned, "source_mode": shell["status"],
              "source_deployment": deployment, "generation": shell["generation"],
              "coverage": shell["coverage"], "notices_checked": len(visible),
              "queries_checked": len(answers), "queries": answers}
    conn.execute("INSERT INTO shift_reviews VALUES(?,?,?,?,?,?,?,?,?,?)", (
        review, route, digest, timestamp, deployment, shell["status"], len(visible),
        1 if shell["coverage"]["complete"] else 0, shell["coverage"]["missing_sequences"],
        json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
    ))
    return report


def shift_review_note(conn, body, role):
    review = ref(body.get("review"), "review")
    row = conn.execute("SELECT * FROM shift_reviews WHERE review=?", (review,)).fetchone()
    if row is None:
        fail("Unknown shift review", "unknown_shift_review", 404)
    return json.loads(row["report"])


def verify_notice(conn, body, role):
    """Recheck a notice reference from a previous passenger search before boarding."""
    route = ref(body.get("route"), "route")
    notice = ref(body.get("notice"), "notice")
    observed_seq = whole(body.get("authority_sequence"), "authority_sequence", 1, 1_000_000)
    timestamp = topology.now()
    planned = plan_time(body, timestamp)
    allocation = switching.allocation(conn, route, timestamp)
    result = result_shell(conn, route, allocation)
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
    # Absence on a lagging replica is not proof the authority never published it.
    if not result["coverage"]["complete"]:
        result.update({"boarding_current": False, "detail": "unverified_due_to_missing_notices"})
        return result
    result.update({"boarding_current": False, "detail": "not_published_for_departure"})
    return result
