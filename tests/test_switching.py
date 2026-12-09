from domain.seed import EAST, NORTH, POLICY, ROUTE
from tests import FerryCase


class CutoverTests(FerryCase):
    def plan(self, slip="E-ORDER"):
        return self.call("review-cutover", {"request": slip, "route": ROUTE, "target": EAST,
                                            "generation": 1}, "operator")

    def test_secondary_with_gap_cannot_be_promoted(self):
        self.refuses("review-cutover", {"request": "UNSAFE", "route": ROUTE, "target": EAST,
                                       "generation": 1}, "unsafe_target", "operator")

    def test_promotion_within_lag_budget_still_requires_exact_watermark(self):
        self.repair_east()
        self.publish()
        self.refuses("review-cutover", {"request": "LAG-PLAN", "route": ROUTE, "target": EAST,
                                       "generation": 1}, "promotion_lag", "operator")

    def test_confirm_changes_primary_and_records_new_generation(self):
        self.repair_east()
        planned = self.plan()
        self.assertEqual(planned["observed_watermark"], 3)
        decision = self.call("confirm-cutover", {"request": planned["request"]})
        self.assertEqual(decision["applied_generation"], 2)
        self.assertEqual(self.call("active-source", {"route": ROUTE})["chosen"]["deployment"], EAST)

    def test_changed_authority_bookmark_invalidates_unapplied_order(self):
        self.repair_east()
        self.plan()
        self.publish()
        self.refuses("confirm-cutover", {"request": "E-ORDER"}, "changed_provenance")

    def test_policy_edit_invalidates_pending_generation(self):
        self.repair_east()
        self.plan()
        self.call("set-route-policy", {**POLICY, "previous": 1, "max_probe_ms": 150})
        self.refuses("confirm-cutover", {"request": "E-ORDER"}, "stale_policy")

    def test_promotion_can_only_be_committed_by_administrator(self):
        self.repair_east()
        self.plan()
        self.refuses("confirm-cutover", {"request": "E-ORDER"}, "forbidden", "operator")

    def test_elapsed_cutover_slip_cannot_be_committed(self):
        self.repair_east()
        self.plan()
        self.instant += 90
        self.refuses("confirm-cutover", {"request": "E-ORDER"}, "cutover_expired")

    def test_second_operator_order_cannot_override_the_first_applied_generation(self):
        self.repair_east()
        first = self.plan("REV-ALPHA")
        another = self.plan("REV-BETA")
        self.assertEqual(first["observed_generation"], another["observed_generation"])
        self.call("confirm-cutover", {"request": first["request"]})
        self.refuses("confirm-cutover", {"request": another["request"]}, "stale_policy")

    def test_retry_of_exact_cutover_review_returns_original_receipt(self):
        self.repair_east()
        reviewed = self.plan("REV-RETRY")
        replayed = self.plan("REV-RETRY")
        self.assertEqual(reviewed, replayed)
        self.call("confirm-cutover", {"request": "REV-RETRY"})
        previous = self.plan("REV-RETRY")
        self.assertEqual(previous["applied_generation"], 2)
