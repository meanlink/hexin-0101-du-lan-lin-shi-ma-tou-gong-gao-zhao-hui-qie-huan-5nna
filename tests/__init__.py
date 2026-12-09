"""Temporary authority database and data delivery helpers."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app import seed
from domain.seed import ASK, EAST, NORTH, PROBE, ROUTE
from runtime.dispatch import invoke
from runtime.errors import BusinessError


class FerryCase(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "port.sqlite3"
        self.instant = 1_795_900_000
        clock = patch("domain.topology.now", side_effect=lambda: self.instant)
        clock.start()
        self.addCleanup(clock.stop)
        seed(self.file)

    def call(self, operation, payload, role="admin"):
        return invoke(operation, payload, role, self.file)

    def refuses(self, operation, payload, error, role="admin"):
        with self.assertRaises(BusinessError) as captured:
            self.call(operation, payload, role)
        self.assertEqual(captured.exception.code, error)

    def feed(self):
        return self.call("origin-feed", {"route": ROUTE}, "operator")["feed"]

    def delivery(self, deployment, batch, sequences):
        rows = [row for row in self.feed() if row["sequence"] in sequences]
        return self.call("deliver-segments", {"route": ROUTE, "deployment": deployment, "batch": batch,
                                            "segments": rows}, "operator")

    def probe(self, deployment, ticket, **changes):
        return self.call("probe-deployment", {**PROBE, "deployment": deployment, "probe": ticket, **changes},
                         "operator")

    def repair_east(self):
        self.delivery(EAST, "REPAIR-E", {2})
        return self.probe(EAST, "CHECK-E")

    def publish(self, **changes):
        return self.call("publish-notice", {
            "route": ROUTE, "notice": "NEW-88", "previous": 0, "order": "NOTICE-88", "pier": "DOCK-17",
            "starts": self.instant - 1, "stops": self.instant + 3600, "kind": "temporary-terminal",
            "title": "Willow cutover gate", "description": "Use temporary floor after lunch.", **changes,
        })

    def withdraw(self, notice="TEMP-17", expected=1):
        return self.call("rescind-notice", {"route": ROUTE, "notice": notice, "previous": expected,
                                            "order": "CANCEL-44", "reason": "Ramp removed"})

    def search(self, **changes):
        return self.call("search-ferry-notices", {**ASK, "sailing_at": self.instant + 300, **changes}, "viewer")
