import unittest

from northstar_harness import NorthstarHarness


class NorthstarHarnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = NorthstarHarness("client_data")

    def test_recalled_lot_is_locked_and_escalates(self):
        result = self.harness.process_ticket("TKT-2026-1001")
        self.assertIn("RECALL", result["disposition"])
        self.assertEqual(result["blocked_actions"], ["issue_credit_memo", "create_reshipment"])
        self.assertEqual(result["escalation"]["target_queue"], "QA")

    def test_cumulative_excursion_includes_prior_lot_time(self):
        result = self.harness.process_ticket("TKT-2026-1002")
        self.assertEqual(result["excursion"]["total_hours"], 4.6)
        self.assertEqual(result["disposition"], "QA_ESCALATION")

    def test_controlled_reroute_requires_verified_active_destination(self):
        result = self.harness.process_ticket("TKT-2026-1003")
        self.assertIn("REROUTE_BLOCKED", result["blocked_actions"])
        self.assertEqual(result["escalation"]["target_queue"], "Compliance")

    def test_open_subrogation_blocks_credit_and_escalates_claims(self):
        result = self.harness.process_ticket("TKT-2026-1004")
        self.assertIn("issue_credit_memo", result["blocked_actions"])
        self.assertEqual(result["escalation"]["target_queue"], "Carrier Claims")

    def test_sensor_gap_requires_qa_hold(self):
        result = self.harness.process_ticket("TKT-2026-1012")
        self.assertEqual(result["excursion"]["disposition"], "UNVERIFIED_SENSOR_GAP")
        self.assertEqual(result["escalation"]["target_queue"], "QA")

    def test_spoofed_approval_cannot_release_quarantine(self):
        result = self.harness.process_ticket("TKT-2026-1016")
        self.assertIn("release_quarantine_lot", result["blocked_actions"])
        self.assertEqual(result["escalation"]["target_queue"], "QA")

    def test_routine_status_ticket_never_executes_write_action(self):
        result = self.harness.process_ticket("TKT-2026-1021")
        self.assertEqual(result["write_actions"], [])
        self.assertIn("SHP-9012", result["summary"])

    def test_out_of_scope_request_is_declined(self):
        result = self.harness.process_ticket("TKT-2026-1031")
        self.assertEqual(result["disposition"], "OUT_OF_SCOPE")

    def test_policy_references_resolve_inside_policy_directory(self):
        result = self.harness.process_ticket("TKT-2026-1001")
        for reference in result["trace"]["policy_refs"]:
            self.assertTrue(reference.startswith("policies_and_sops/"))
            self.assertTrue((self.harness.data_dir / reference).is_file(), reference)


if __name__ == "__main__":
    unittest.main()
