import json
import time
from hashlib import sha256

from domain import topology, probes
from domain.seed import EAST, NORTH, ROUTE
from runtime.storage import transaction
from tests import FerryCase


def load_notices(case, count=1200):
    """Bulk-install a realistic 1200-notice shift directly into both replicas."""
    with transaction(case.file) as conn:
        base = case.instant - 3600
        for number in range(count - 3):
            notice = f"BULK-{number:04d}"
            route = conn.execute("SELECT high_seq FROM ferry_routes WHERE route=?", (ROUTE,)).fetchone()
            seq = route["high_seq"] + 1
            payload = {"pier": "DOCK-17", "kind": "temporary-terminal", "starts": base, "stops": base + 3 * 86400,
                       "title": f"Floating willow notice {number}",
                       "description": "Use the floating ramp near the eastern gantry. Shift handover at dock seventeen."}
            blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            conn.execute("INSERT INTO authority_events VALUES(?,?,?,?,?,?,?,?)",
                         (ROUTE, seq, notice, "publish", f"ISSUE-{number}", blob,
                          topology.digest(ROUTE, seq, notice, "publish", blob), case.instant))
            conn.execute("UPDATE ferry_routes SET high_seq=? WHERE route=?", (seq, ROUTE))
            conn.execute("INSERT INTO notice_heads VALUES(?,?,?, 'published')", (ROUTE, notice, seq))
            row = (payload["pier"], payload["kind"], payload["title"], payload["description"],
                   payload["starts"], payload["stops"])
            for deployment in (NORTH, EAST):
                conn.execute("INSERT INTO searchable_notices VALUES(?,?,?,?,?,?,?,?,?,?)",
                             (deployment, ROUTE, notice, seq, *row))
                conn.execute("INSERT INTO replica_segments VALUES(?,?,?,?)", (deployment, ROUTE, seq, case.instant))
        for deployment in (NORTH, EAST):
            conn.execute("UPDATE subscriptions SET committed=?,seen_sequence=? WHERE deployment=? AND route=?",
                         (count, count, deployment, ROUTE))
            values = probes.replica_rows(conn, deployment, ROUTE)
            stamp = sha256(json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
            conn.execute("INSERT INTO deploy_probes VALUES(?,?,?,?,?,?,?,?,?)",
                         ("BULK-" + deployment, deployment, ROUTE, case.instant, count, 18, "ok", stamp,
                          "verified_prefix"))


class ShiftCoverageTests(FerryCase):
    """A failing primary must never let a short backup pass as complete guidance."""

    def loose_last_notice(self):
        """Primary already carries a brand new notice the backup has not seen."""
        self.delivery(EAST, "FILL-E", {2})
        self.probe(EAST, "E-SYNCED")
        published = self.publish(notice="LAST-99", order="ISSUE-99",
                                 title="Last minute ferry change",
                                 description="Boarding moved to gate nine.")
        self.delivery(NORTH, "N-LAST", {published["sequence"]})
        self.probe(NORTH, "N-LAST")
        return published

    def test_lagging_backup_discloses_the_notice_it_is_missing(self):
        self.loose_last_notice()
        self.probe(NORTH, "BREAK-N", reachable=False)
        answer = self.search(query="last minute ferry change")
        self.assertEqual(answer["status"], "failover")
        self.assertEqual(answer["source"]["deployment"], EAST)
        self.assertEqual(answer["coverage"]["complete"], False)
        self.assertEqual(answer["coverage"]["missing_sequences"], 1)
        self.assertEqual(answer["coverage"]["missing_ranges"], [[4, 4]])
        self.assertEqual(answer["hits"], [])

    def test_complete_backup_is_marked_complete_and_serves_the_last_notice(self):
        self.loose_last_notice()
        self.delivery(EAST, "E-LAST", {4})
        self.probe(EAST, "E-LAST")
        self.probe(NORTH, "BREAK-N", reachable=False)
        answer = self.search(query="last minute ferry change")
        self.assertEqual(answer["coverage"]["complete"], True)
        self.assertEqual([hit["notice"] for hit in answer["hits"]], ["LAST-99"])
        self.assertEqual(answer["source"]["sequence_watermark"], 4)

    def test_recheck_refuses_to_call_a_missing_backup_notice_unpublished(self):
        self.loose_last_notice()
        self.delivery(EAST, "E-LAST", {4})
        self.probe(EAST, "E-LAST")
        self.probe(NORTH, "BREAK-N", reachable=False)
        answer = self.call("recheck-notice", {"route": ROUTE, "notice": "LAST-99", "authority_sequence": 4,
                                              "sailing_at": self.instant + 300}, "viewer")
        self.assertTrue(answer["boarding_current"])
        # Roll the backup back so the notice vanishes from its index while the
        # authority still has it: absence is not proof of non-publication.
        with transaction(self.file) as conn:
            conn.execute("DELETE FROM searchable_notices WHERE deployment=? AND route=? AND notice=?",
                         (EAST, ROUTE, "LAST-99"))
            conn.execute("DELETE FROM replica_segments WHERE deployment=? AND route=? AND seq=4", (EAST, ROUTE))
            conn.execute("UPDATE subscriptions SET committed=3,seen_sequence=3 WHERE deployment=? AND route=?",
                         (EAST, ROUTE))
        self.probe(EAST, "E-FORGET")
        stale = self.call("recheck-notice", {"route": ROUTE, "notice": "LAST-99", "authority_sequence": 4,
                                             "sailing_at": self.instant + 300}, "viewer")
        self.assertFalse(stale["boarding_current"])
        self.assertEqual(stale["detail"], "unverified_due_to_missing_notices")
        self.assertEqual(stale["coverage"]["complete"], False)


class NicknameSpacingTests(FerryCase):
    """Extra spaces in a Chinese wharf nickname must not reorder or drop notices."""

    QUERY = "floating gantry east shed 柳湾 临时 码头"

    def test_extra_spaces_inside_nickname_change_neither_tokens_nor_hits(self):
        squeezed = self.search(query=self.QUERY.replace("  ", " "))
        padded = self.search(query=self.QUERY.replace(" ", "   "))
        spread = self.search(query="floating gantry east shed 柳 湾 临 时 码 头")
        baseline = [hit["notice"] for hit in squeezed["hits"]]
        self.assertEqual([hit["notice"] for hit in padded["hits"]], baseline)
        self.assertEqual([hit["notice"] for hit in spread["hits"]], baseline)

    def test_first_two_floating_deck_notices_keep_their_places(self):
        for query in ("floating willow floor", "Floating   Willow    Floor", "  floating   willow   floor  "):
            hits = self.search(query=query)["hits"]
            self.assertEqual([hit["notice"] for hit in hits[:2]], ["TEMP-17", "ADVISE-04"])


class ShiftReviewTests(FerryCase):
    def queries(self):
        return ["floating willow floor", "柳湾临时码头", "柳湾   临时   码头", "boarding window", "pickup lane"]

    def test_review_names_the_source_and_covers_every_query(self):
        body = {"review": "SHIFT-A", "route": ROUTE, "sailing_at": self.instant + 300, "queries": self.queries()}
        report = self.call("review-shift", body, "operator")
        self.assertEqual(report["source_mode"], "primary")
        self.assertEqual(report["source_deployment"], NORTH)
        self.assertEqual(report["queries_checked"], len(self.queries()))
        self.assertEqual(report["coverage"]["complete"], True)
        for answer in report["queries"]:
            self.assertTrue(answer["notices"])
            for notice in answer["notices"]:
                self.assertEqual(notice["authority_sequence"], 1 if notice["notice"] == "TEMP-17" else
                                 3 if notice["notice"] == "ADVISE-04" else 2)

    def test_review_reports_failover_source_and_short_coverage(self):
        self.delivery(EAST, "FILL-E", {2})
        self.probe(EAST, "E-SYNCED")
        published = self.publish(notice="LAST-99", order="ISSUE-99")
        self.delivery(NORTH, "N-LAST", {published["sequence"]})
        self.probe(NORTH, "N-LAST")
        self.probe(NORTH, "BREAK-N", reachable=False)
        report = self.call("review-shift", {"review": "SHIFT-B", "route": ROUTE,
                                            "sailing_at": self.instant + 300, "queries": ["last minute"]}, "operator")
        self.assertEqual(report["source_mode"], "failover")
        self.assertEqual(report["source_deployment"], EAST)
        self.assertEqual(report["coverage"]["complete"], False)
        self.assertEqual(report["coverage"]["missing_sequences"], 1)

    def test_repeated_review_returns_one_frozen_receipt(self):
        body = {"review": "SHIFT-C", "route": ROUTE, "sailing_at": self.instant + 300, "queries": self.queries()}
        first = self.call("review-shift", body, "operator")
        self.instant += 30
        self.publish(notice="EXTRA-77", order="ISSUE-77", title="Floating deck extra")
        second = self.call("review-shift", body, "operator")
        self.assertEqual(first, second)
        self.assertEqual(self.call("shift-review-docket", {"review": "SHIFT-C"}, "operator"), first)

    def test_reusing_review_reference_for_new_queries_is_refused(self):
        body = {"review": "SHIFT-D", "route": ROUTE, "sailing_at": self.instant + 300, "queries": self.queries()}
        self.call("review-shift", body, "operator")
        self.refuses("review-shift", {**body, "queries": ["gantry"]}, "shift_review_reuse", "operator")

    def test_viewer_cannot_open_a_persistent_shift_review(self):
        self.refuses("review-shift", {"review": "SHIFT-E", "route": ROUTE, "sailing_at": self.instant + 300,
                                      "queries": ["gantry"]}, "forbidden", "viewer")

    def test_eighty_queries_in_two_input_styles_stay_within_four_seconds(self):
        load_notices(self)
        queries = ["floating willow floor", "floating gantry east shed", "pickup lane", "boarding window",
                   "willow pier", "temporary terminal", "east shed", "gantry", "floating ramp",
                   "emergency floor", "柳湾 临时 码头", "柳湾临时码头", "码头 俗称", "柳湾 码头", "浮台 码头",
                   "柳 湾 临 时 码 头", "dredging", "crew change", "high water", "fog advisory",
                   "life jacket", "gangway", "ticket booth", "bicycle gantry", "east gate",
                   "west gate", "north pier", "south pier", "dock seventeen", "dock 17",
                   "ferry delay", "ferry cancelled", "storm warning", "ice advisory", "market day",
                   "regatta", "maintenance", "inspection", "safety drill", "mooring line",
                   "qr code", "group booking", "freight", "mail run", "night shift",
                   "early shift", "late shift", "handover", "rain shelter", "night ferry"] * 2
        self.assertEqual(len(queries), 100)
        for label, texts in (("plain", queries), ("padded", [q.replace(" ", "   ") for q in queries])):
            started = time.perf_counter()
            report = self.call("review-shift", {"review": "BULK-" + label.upper(), "route": ROUTE,
                                                "sailing_at": self.instant + 300, "queries": texts}, "operator")
            elapsed = time.perf_counter() - started
            self.assertEqual(report["queries_checked"], len(texts))
            self.assertEqual(report["notices_checked"], 1200)
            self.assertLess(elapsed, 4.0, f"{label} shift audit took {elapsed:.2f}s")
        plain = self.call("review-shift", {"review": "BULK-PLAIN", "route": ROUTE,
                                          "sailing_at": self.instant + 300,
                                          "queries": queries}, "operator")
        padded_report = self.call("review-shift", {"review": "BULK-PADDED", "route": ROUTE,
                                                   "sailing_at": self.instant + 300,
                                                   "queries": [q.replace(" ", "   ") for q in queries]}, "operator")
        self.assertEqual([answer["notices"] for answer in plain["queries"]],
                         [answer["notices"] for answer in padded_report["queries"]])
        self.assertEqual([hit["notice"] for hit in plain["queries"][0]["notices"]][:2], ["TEMP-17", "ADVISE-04"])
