from domain.seed import ROUTE
from runtime.errors import BusinessError
from tests import FerryCase


class AuthorityJournalTests(FerryCase):
    def test_revision_advances_crossing_watermark(self):
        released = self.publish()
        self.assertEqual(released["sequence"], 4)
        self.assertEqual(self.feed()[-1]["stamp"], released["stamp"])

    def test_second_notice_revision_requires_current_notice_sequence(self):
        released = self.publish()
        after = self.publish(previous=released["sequence"], title="East temporary floor", order="EXCHANGE-90")
        self.assertEqual(after["sequence"], 5)
        self.assertEqual(self.feed()[-1]["notice"], "NEW-88")

    def test_rescinded_notice_reference_cannot_be_reissued(self):
        withdrawn = self.withdraw()
        fields = {"route": ROUTE, "notice": "TEMP-17", "previous": withdrawn["sequence"], "order": "REISSUE-17",
                  "pier": "DOCK-17", "starts": self.instant, "stops": self.instant + 600,
                  "kind": "temporary-terminal", "title": "Temporary gate", "description": "Force old notice"}
        self.refuses("publish-notice", fields, "terminal_rescission")

    def test_out_of_region_pier_is_ineligible_for_temporary_crossing(self):
        self.call("register-pier", {"pier": "FAR-DOCK", "region": "COAST", "name": "Outer dock", "aliases": "outer"})
        with self.assertRaisesRegex(BusinessError, "outside"):
            self.publish(pier="FAR-DOCK")
        self.assertEqual(len(self.feed()), 3)

    def test_feed_uses_strictly_greater_cursor_and_limit(self):
        data = self.call("origin-feed", {"route": ROUTE, "after": 1, "limit": 1}, "operator")
        self.assertEqual(data["authority_watermark"], 3)
        self.assertEqual([row["sequence"] for row in data["feed"]], [2])

    def test_viewer_cannot_consume_the_regional_replication_feed(self):
        self.refuses("origin-feed", {"route": ROUTE}, "forbidden", "viewer")

    def test_rescission_requires_exact_notice_revision(self):
        self.refuses("rescind-notice", {"route": ROUTE, "notice": "TEMP-17", "previous": 2,
                                      "order": "OUTDATED", "reason": "Obsolete dispatch"}, "stale_notice")
