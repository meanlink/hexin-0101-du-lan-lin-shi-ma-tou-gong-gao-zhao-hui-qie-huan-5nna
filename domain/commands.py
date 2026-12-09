"""Role permissions for port authority, infrastructure operators and ferry riders."""
from domain import mirrors, probes, recovery, searching, switching, topology

ALL = {"admin", "operator", "viewer"}
STAFF = {"admin", "operator"}
ADMIN = {"admin"}

OPERATIONS = {
    "register-crossing": (topology.register_route, ADMIN),
    "register-pier": (topology.register_pier, ADMIN),
    "publish-notice": (topology.update_notice, ADMIN),
    "rescind-notice": (topology.rescind, ADMIN),
    "origin-feed": (topology.feed, STAFF),
    "enroll-deployment": (mirrors.enroll, ADMIN),
    "subscribe-crossing": (mirrors.subscribe, STAFF),
    "deliver-segments": (mirrors.ingest, STAFF),
    "delivery-docket": (mirrors.delivery_report, STAFF),
    "regional-watermark": (mirrors.watermarks, STAFF),
    "probe-deployment": (probes.issue, STAFF),
    "probe-history": (probes.monitor, STAFF),
    "rebuild-verified-index": (recovery.repair, ADMIN),
    "rebuild-docket": (recovery.repair_note, STAFF),
    "rebuild-worklist": (recovery.worklist, STAFF),
    "set-route-policy": (switching.configure, ADMIN),
    "active-source": (switching.routing, STAFF),
    "review-cutover": (switching.propose, STAFF),
    "cutover-slip": (switching.slip, STAFF),
    "confirm-cutover": (switching.promote, ADMIN),
    "search-ferry-notices": (searching.search, ALL),
    "recheck-notice": (searching.verify_notice, ALL),
    "review-shift": (searching.shift_review, STAFF),
    "shift-review-docket": (searching.shift_review_note, STAFF),
}

NO_REPLAY = {
    "origin-feed", "delivery-docket", "regional-watermark", "probe-history",
    "active-source", "cutover-slip", "search-ferry-notices", "recheck-notice", "rebuild-worklist",
}
