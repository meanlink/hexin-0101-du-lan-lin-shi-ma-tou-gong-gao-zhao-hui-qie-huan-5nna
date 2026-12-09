from domain.seed import EAST, NORTH, ROUTE
from runtime.storage import transaction
from tests import FerryCase


class ProbeTests(FerryCase):
    def test_local_projection_corruption_detected_against_authority(self):
        with transaction(self.file) as conn:
            conn.execute("UPDATE searchable_notices SET title='broken projection' WHERE deployment=?", (NORTH,))
        result = self.probe(NORTH, "DETECT-BROKEN")
        self.assertEqual(result["status"], "degraded")
        self.assertEqual(result["note"], "content_mismatch")

    def test_healthy_probe_for_old_watermark_is_not_current_after_ingest(self):
        self.delivery(EAST, "RESTORE-E", {2})
        state = self.call("active-source", {"route": ROUTE})
        self.assertIn("unverified_watermark", state["secondary"]["reasons"])
        self.probe(EAST, "NEW-E")
        self.assertTrue(self.call("active-source", {"route": ROUTE})["secondary"]["eligible"])

    def test_half_open_freshness_at_exact_limit(self):
        self.instant += 180
        checks = self.call("active-source", {"route": ROUTE})
        self.assertIn("expired_probe", checks["primary"]["reasons"])

    def test_wire_latency_above_policy_blocks_search(self):
        self.probe(NORTH, "SLOW-N", elapsed_ms=221)
        status = self.call("active-source", {"route": ROUTE})
        self.assertIn("slow_probe", status["primary"]["reasons"])

    def test_elapsed_lag_distinguishes_long_wait_from_single_fresh_event(self):
        self.publish()
        self.instant += 121
        self.probe(NORTH, "CHECK-FRESH")
        status = self.call("active-source", {"route": ROUTE})
        self.assertEqual(status["primary"]["lag_sequences"], 1)
        self.assertIn("elapsed_lag", status["primary"]["reasons"])

    def test_identical_probe_ref_is_stable_without_reobserving(self):
        first = self.probe(NORTH, "N-MEASURE")
        self.instant += 60
        self.assertEqual(self.probe(NORTH, "N-MEASURE"), first)
