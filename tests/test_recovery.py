from domain.seed import EAST, NORTH, ROUTE
from runtime.storage import transaction
from tests import FerryCase


class ReplicaRescueTests(FerryCase):
    def corrupt_north(self):
        with transaction(self.file) as conn:
            conn.execute("UPDATE searchable_notices SET title='damaged node' WHERE deployment=?", (NORTH,))
        return self.probe(NORTH, "INV-NORTH")["probe"]

    def request(self, **changes):
        return {"route": ROUTE, "deployment": NORTH, "repair": "REBUILD-N", "diagnosed_probe": "INV-NORTH",
                **changes}

    def test_rebuild_recovers_rows_but_requires_fresh_probe(self):
        self.corrupt_north()
        result = self.call("rebuild-verified-index", self.request())
        self.assertEqual((result["watermark"], result["recovered_rows"]), (3, 3))
        self.assertEqual(self.search()["status"], "source_unavailable")
        pending = self.call("rebuild-worklist", {"route": ROUTE})
        self.assertEqual(pending["verification_required"][0]["repair"], "REBUILD-N")
        self.probe(NORTH, "NO-CORRUPTION")
        self.assertEqual(self.search()["hits"][0]["notice"], "TEMP-17")

    def test_healthy_projection_cannot_rebuild_under_stale_diagnosis(self):
        self.refuses("rebuild-verified-index", self.request(diagnosed_probe="N-READY"), "no_current_corruption")

    def test_rebuild_is_fenced_to_a_contiguous_accepted_prefix(self):
        self.corrupt_north()
        with transaction(self.file) as conn:
            conn.execute("DELETE FROM replica_segments WHERE deployment=? AND seq=2", (NORTH,))
        self.refuses("rebuild-verified-index", self.request(), "repair_gap")
        self.assertEqual(self.search()["status"], "source_unavailable")

    def test_rebuild_notice_keeps_provenance_and_preserves_secondary(self):
        self.corrupt_north()
        actual = self.call("rebuild-verified-index", self.request())
        self.assertEqual(actual["diagnosed_probe"], "INV-NORTH")
        self.assertEqual(self.call("rebuild-docket", {"repair": "REBUILD-N"}, "operator"), actual)
        east = self.call("regional-watermark", {"route": ROUTE, "deployment": EAST}, "operator")
        self.assertEqual(east["missing_ranges"], [[2, 2]])

    def test_read_only_operator_cannot_replace_projection(self):
        self.corrupt_north()
        self.refuses("rebuild-verified-index", self.request(), "forbidden", "operator")

    def test_rebuild_idempotency_is_scoped_to_original_diagnosis(self):
        self.corrupt_north()
        first = self.call("rebuild-verified-index", self.request())
        self.assertEqual(self.call("rebuild-verified-index", self.request()), first)
        self.refuses("rebuild-verified-index", self.request(deployment=EAST), "repair_reuse")
