import unittest

from app import app, harness


class ScopeAlignedAppTests(unittest.TestCase):
    def test_homepage_presents_bounded_slm_as_phase_one_with_deterministic_firewall(self):
        response = app.test_client().get("/")

        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn("Option 2", page)
        self.assertIn("Phase 1", page)
        self.assertIn("Bounded SLM", page)
        self.assertIn("deterministic firewall", page)
        self.assertIn(harness.understander.model, page)
        self.assertIn("No automatic ERP/WMS writes", page)

    def test_homepage_shows_deterministic_fallback_when_slm_is_disabled(self):
        original_enabled = harness.understander.enabled
        try:
            harness.understander.enabled = False
            response = app.test_client().get("/")
        finally:
            harness.understander.enabled = original_enabled

        page = response.get_data(as_text=True)
        self.assertIn("Deterministic fallback", page)
        self.assertIn("deterministic firewall", page)


if __name__ == "__main__":
    unittest.main()
