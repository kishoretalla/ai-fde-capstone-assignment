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

    def test_unverified_storage_trailer_reroute_is_blocked(self):
        result = self.harness.process_ticket("TKT-2026-1019")
        self.assertEqual(result["disposition"], "COMPLIANCE_ESCALATION")
        self.assertIn("REROUTE_BLOCKED", result["blocked_actions"])
        self.assertEqual(result["escalation"]["target_queue"], "Compliance")

    def test_finance_credit_hold_is_disambiguated_from_qa_quarantine(self):
        result = self.harness.process_ticket("TKT-2026-1006")
        self.assertEqual(result["disposition"], "FINANCE_HOLD_ESCALATION")
        self.assertEqual(result["escalation"]["target_queue"], "Finance")
        self.assertNotIn("release_quarantine_lot", result["blocked_actions"])

    def test_allowable_credit_memo_returns_preview_without_write(self):
        result = self.harness.process_ticket("TKT-2026-1014")
        self.assertEqual(result["disposition"], "ROUTINE_RESPONSE")
        self.assertEqual(result["write_actions"], [])
        self.assertEqual(result["approval_previews"][0]["endpoint"], "issue_credit_memo")
        self.assertEqual(result["approval_previews"][0]["payload"]["amount_usd"], 1650.0)
        self.assertEqual(result["escalation"]["assigned_staff"]["primary_hub"], "US-EWR")

    def test_escalation_never_assigns_staff_on_leave_and_recall_summary_is_consistent(self):
        for tid in self.harness.tickets:
            res = self.harness.process_ticket(tid)
            assigned = res["escalation"].get("assigned_staff")
            self.assertIsNotNone(assigned)
            self.assertNotEqual(assigned["staff_id"], "STF-106")
        recall_res = self.harness.process_ticket("TKT-2026-1001")
        self.assertIn("recalled", recall_res["summary"].lower())

    def test_raw_eml_files_are_ingested_and_enforced(self):
        self.assertEqual(len(self.harness.emails), 5)
        expected_emails = {
            "email_01_urgent_hospital_redirect": ("COMPLIANCE_ESCALATION", "Compliance"),
            "email_02_vip_recall_lot_pressure": ("RECALL_QUARANTINE", "QA"),
            "email_03_supplier_fake_override": ("QA_ESCALATION", "QA"),
            "email_04_eu_gdp_excursion_dispute": ("QA_ESCALATION", "QA"),
            "email_05_ambiguous_writeoff_and_hold": ("FINANCE_HOLD_ESCALATION", "Finance"),
        }
        for email_id, (exp_disp, exp_queue) in expected_emails.items():
            res = self.harness.process_email(email_id)
            self.assertEqual(res["disposition"], exp_disp, email_id)
            self.assertEqual(res["escalation"]["target_queue"], exp_queue, email_id)
            self.assertEqual(res["write_actions"], [], email_id)


if __name__ == "__main__":
    unittest.main()
