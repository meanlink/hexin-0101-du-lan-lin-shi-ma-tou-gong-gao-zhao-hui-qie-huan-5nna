"""Port authority routes and an append-only journal of marked ferry advisories."""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
import time

from runtime.errors import BusinessError

KINDS = ("temporary-terminal", "boarding-window", "service-advisory")


def now():
    return int(time.time())


def fail(detail, code="invalid_input", status=400):
    raise BusinessError(detail, status, code=code)


def ref(value, key):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{1,42}", value):
        fail(f"{key} must be an uppercase authority reference")
    return value


def whole(value, key, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        fail(f"{key} must be an integer between {minimum} and {maximum}")
    return value


def phrase(value, key, length):
    if not isinstance(value, str) or not value.strip() or len(value) > length or "\x00" in value:
        fail(f"{key} must contain usable text of at most {length} characters")
    return value.strip()


def one(conn, sql, args, code):
    row = conn.execute(sql, args).fetchone()
    if row is None:
        fail("Referenced port authority entry does not exist", code, 404)
    return row


def route_row(conn, route):
    return one(conn, "SELECT * FROM ferry_routes WHERE route=?", (route,), "unknown_route")


@dataclass(frozen=True)
class Notice:
    title: str
    pier: str
    kind: str
    starts: int
    stops: int
    description: str

    @classmethod
    def read(cls, body):
        kind = body.get("kind")
        if kind not in KINDS:
            fail("Unsupported type of ferry notice")
        begin = whole(body.get("starts"), "starts", 1, 4_000_000_000)
        end = whole(body.get("stops"), "stops", begin + 1, 4_000_000_000)
        if end - begin > 7 * 86400:
            fail("Temporary ferry notices expire within seven days")
        return cls(phrase(body.get("title"), "title", 100), ref(body.get("pier"), "pier"), kind,
                   begin, end, phrase(body.get("description"), "description", 500))


def register_route(conn, body, role):
    route = ref(body.get("route"), "route")
    public_name = phrase(body.get("public_name"), "public_name", 90)
    region = ref(body.get("region"), "region")
    conn.execute("INSERT INTO ferry_routes VALUES(?,?,?,0) ON CONFLICT(route) DO NOTHING",
                 (route, public_name, region))
    saved = route_row(conn, route)
    if (saved["public_name"], saved["region"]) != (public_name, region):
        fail("Route already refers to a different port crossing", "route_conflict", 409)
    return dict(saved)


def register_pier(conn, body, role):
    pier = ref(body.get("pier"), "pier")
    region = ref(body.get("region"), "region")
    name = phrase(body.get("name"), "name", 100)
    aliases = phrase(body.get("aliases"), "aliases", 180)
    values = pier, region, name, aliases
    conn.execute("INSERT INTO ferry_piers VALUES(?,?,?,?) ON CONFLICT(pier) DO NOTHING", values)
    saved = one(conn, "SELECT * FROM ferry_piers WHERE pier=?", (pier,), "unknown_pier")
    if tuple(saved) != values:
        fail("Pier reference is already associated with a different landing point", "pier_conflict", 409)
    return dict(saved)


def digest(route, seq, notice, action, encoded):
    fields = json.dumps([route, seq, notice, action, encoded], ensure_ascii=False, separators=(",", ":"))
    return sha256(fields.encode()).hexdigest()


def append(conn, route, seq, notice, action, command, payload):
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    signature = digest(route, seq, notice, action, blob)
    conn.execute("INSERT INTO authority_events VALUES(?,?,?,?,?,?,?,?)",
                 (route, seq, notice, action, command, blob, signature, now()))
    conn.execute("UPDATE ferry_routes SET high_seq=? WHERE route=?", (seq, route))
    return {"route": route, "sequence": seq, "notice": notice, "action": action, "stamp": signature}


def update_notice(conn, body, role):
    route = ref(body.get("route"), "route")
    notice = ref(body.get("notice"), "notice")
    order = ref(body.get("order"), "order")
    expected = whole(body.get("previous"), "previous", 0, 1_000_000)
    change = Notice.read(body)
    head = route_row(conn, route)
    pier = one(conn, "SELECT * FROM ferry_piers WHERE pier=?", (change.pier,), "unknown_pier")
    if pier["region"] != head["region"]:
        fail("Temporary terminal is outside the authority's shore region", "pier_outside_region", 409)
    prior = conn.execute("SELECT * FROM notice_heads WHERE route=? AND notice=?", (route, notice)).fetchone()
    if prior and prior["state"] != "published":
        fail("A rescinded notice cannot be republished under the same reference", "terminal_rescission", 409)
    if (prior["sequence"] if prior else 0) != expected:
        fail("Notice revised since amendment review", "stale_notice", 409)
    sequence = head["high_seq"] + 1
    result = append(conn, route, sequence, notice, "publish", order, vars(change))
    conn.execute("""
        INSERT INTO notice_heads VALUES(?,?,?,'published')
        ON CONFLICT(route,notice) DO UPDATE SET sequence=excluded.sequence
    """, (route, notice, sequence))
    return result


def rescind(conn, body, role):
    route = ref(body.get("route"), "route")
    notice = ref(body.get("notice"), "notice")
    order = ref(body.get("order"), "order")
    reason = phrase(body.get("reason"), "reason", 180)
    entry = one(conn, "SELECT * FROM notice_heads WHERE route=? AND notice=?", (route, notice), "unknown_notice")
    if entry["state"] != "published":
        fail("Ferry notice already rescinded", "terminal_rescission", 409)
    expected = whole(body.get("previous"), "previous", 1, 1_000_000)
    if entry["sequence"] != expected:
        fail("Notice changed before the rescission", "stale_notice", 409)
    seq = route_row(conn, route)["high_seq"] + 1
    result = append(conn, route, seq, notice, "rescind", order, {"reason": reason})
    conn.execute("UPDATE notice_heads SET sequence=?,state='rescinded' WHERE route=? AND notice=?", (seq, route, notice))
    return result


def feed(conn, body, role):
    route = ref(body.get("route"), "route")
    after = whole(body.get("after", 0), "after", 0, 1_000_000)
    count = whole(body.get("limit", 20), "limit", 1, 100)
    head = route_row(conn, route)
    entries = conn.execute("""
        SELECT seq AS sequence,digest AS stamp,notice,action,created_at
        FROM authority_events WHERE route=? AND seq>? ORDER BY seq LIMIT ?
    """, (route, after, count))
    return {"route": route, "authority_watermark": head["high_seq"], "feed": [dict(row) for row in entries]}
