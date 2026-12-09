from domain.seed import EAST, NORTH, ROUTE
from tests import FerryCase


class DeliveryTests(FerryCase):
    def test_verified_future_segment_stays_invisible_until_gap_filled(self):
        old = self.call("regional-watermark", {"route": ROUTE, "deployment": EAST}, "operator")
        self.assertEqual(old["missing_ranges"], [[2, 2]])
        self.assertEqual((old["committed"], old["seen_sequence"]), (1, 3))
        fixed = self.delivery(EAST, "TEST-FIX", {2})
        self.assertEqual((fixed["watermark"]["committed"], fixed["watermark"]["pending_gap_count"]), (3, 0))

    def test_malformed_stamp_does_not_advance_committed_sequence(self):
        report = self.call("delivery-docket", {"batch": "E-BASE"}, "operator")
        self.assertEqual(report["rejected"], [{"row": 3, "reason": "stamp_mismatch"}])
        self.assertEqual(report["accepted"], 2)

    def test_batch_docket_cannot_be_reused_for_changed_payload(self):
        request = {"route": ROUTE, "deployment": EAST, "batch": "E-BASE", "segments": self.feed()}
        self.refuses("deliver-segments", request, "batch_reuse", "operator")

    def test_unknown_sequence_and_malformed_rows_are_isolated(self):
        mixed = self.call("deliver-segments", {"route": ROUTE, "deployment": EAST, "batch": "BAD-LINES",
                          "segments": [37, {"sequence": 100, "stamp": "garbage"}, self.feed()[1]]}, "operator")
        self.assertEqual([row["reason"] for row in mixed["rejected"]],
                         ["sequence_shape", "unknown_upstream_sequence"])
        self.assertEqual(mixed["watermark"]["committed"], 3)

    def test_duplicate_segment_does_not_create_duplicate_index_entries(self):
        duplicate = self.delivery(NORTH, "DUP-NORTH", {1, 2, 3})
        self.assertEqual(duplicate["accepted"], 0)
        self.assertEqual(duplicate["watermark"]["committed"], 3)

    def test_rescission_applied_on_one_deployment_does_not_write_the_other_replica(self):
        self.repair_east()
        changed = self.withdraw()["sequence"]
        self.delivery(EAST, "E-CANCEL", {changed})
        primary = self.call("regional-watermark", {"route": ROUTE, "deployment": NORTH})
        backup = self.call("regional-watermark", {"route": ROUTE, "deployment": EAST})
        self.assertEqual((primary["committed"], backup["committed"]), (3, 4))
