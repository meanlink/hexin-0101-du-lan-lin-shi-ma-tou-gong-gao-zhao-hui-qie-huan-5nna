from domain.seed import EAST, NORTH, ROUTE
from tests import FerryCase


class PassengerSearchTests(FerryCase):
    def test_materialized_primary_serves_weighted_title_match(self):
        answer = self.search()
        self.assertEqual(answer["status"], "primary")
        self.assertEqual(answer["hits"][0]["notice"], "TEMP-17")
        self.assertEqual(answer["hits"][0]["source_deployment"], NORTH)

    def test_cjk_and_fullwidth_terms_find_pier_alias(self):
        self.assertTrue(self.search(query="柳湾 ＦＬＯＡＴＩＮＧ")["hits"])

    def test_primary_failure_and_gapped_backup_return_no_guidance(self):
        self.probe(NORTH, "BREAK-N", reachable=False)
        refused = self.search()
        self.assertEqual(refused["status"], "source_unavailable")
        self.assertEqual(refused["hits"], [])
        self.assertIn("sequence_gap", refused["source_failures"]["secondary"])

    def test_healthy_backup_includes_watermark_and_rebuild_after_replication(self):
        self.repair_east()
        self.probe(NORTH, "BREAK-N", reachable=False)
        response = self.search()
        self.assertEqual(response["status"], "failover")
        self.assertEqual(response["source"]["deployment"], EAST)
        self.assertEqual(response["source"]["sequence_watermark"], 3)

    def test_independent_rescission_fence_blocks_a_stale_replica_row(self):
        self.repair_east()
        self.probe(NORTH, "BREAK-N", reachable=False)
        self.withdraw()
        answer = self.search()
        self.assertEqual(answer["status"], "failover")
        self.assertEqual(answer["source"]["lag_sequences"], 1)
        self.assertEqual(answer["current_authority_suppressions"], 1)
        self.assertNotIn("TEMP-17", {hit["notice"] for hit in answer["hits"]})

    def test_old_passenger_receipt_fails_after_authority_amendment(self):
        old = self.search()["hits"][0]
        self.publish(notice=old["notice"], previous=old["authority_sequence"], title="Other ship arrival")
        good = self.call("recheck-notice", {"route": ROUTE, "notice": old["notice"],
                         "authority_sequence": old["authority_sequence"], "sailing_at": self.instant + 300}, "viewer")
        self.assertFalse(good["boarding_current"])

    def test_end_time_is_exclusive_even_if_source_is_healthy(self):
        exact = self.instant + 300
        change = self.publish(stops=exact, title="Rare zebra boarding")
        self.delivery(NORTH, "ZEBRA-UPDATE", {change["sequence"]})
        self.probe(NORTH, "NEW-WATERMARK")
        self.assertTrue(self.search(query="ZEBRA", sailing_at=exact - 1)["hits"])
        self.assertEqual(self.search(query="ZEBRA", sailing_at=exact)["hits"], [])
