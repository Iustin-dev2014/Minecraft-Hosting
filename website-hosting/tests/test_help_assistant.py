import importlib.util
import pathlib
import unittest
from flask import Flask

ROOT = pathlib.Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("umn_help_assistant_test", ROOT / "scripts" / "umn_help_assistant.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class NeedHelpAssistantTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = "test-only-session-secret"
        MODULE.register_help_assistant(self.app, lambda: {"account": {"role": "Owner"}, "dashboard_url": "https://owner.umn.internal"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as state:
            state["username"] = "owner"
            state["csrf"] = "test-csrf"

    def test_help_page_requires_login(self):
        anonymous = self.app.test_client()
        response = anonymous.get("/help")
        self.assertEqual(response.status_code, 302)

    def test_help_page_renders_for_authenticated_user(self):
        response = self.client.get("/help")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Need Help?", response.data)

    def test_help_page_exposes_monthly_ai_usage_graphs_and_quota_request(self):
        response = self.client.get("/help")
        self.assertEqual(response.status_code, 200)
        for marker in (b'id="usagePanel"', b'id="usageMessages"', b'id="usageTokens"',
                       b'id="usageMinutes"', b'/api/help/ai/usage', b'Solicit'):
            self.assertIn(marker, response.data)

    def test_ai_usage_proxy_requires_login(self):
        anonymous = self.app.test_client()
        response = anonymous.get("/api/help/ai/usage")
        self.assertEqual(response.status_code, 401)

    def test_help_page_includes_local_cloud_selector_and_site_warning(self):
        response = self.client.get("/help")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="aiMode"', response.data)
        self.assertIn(b'id="providerSlot"', response.data)
        self.assertIn(b'id="localAiWarning"', response.data)
        self.assertIn(b'/api/help/ai/options', response.data)

    def test_local_mode_hides_cloud_controls_and_requires_explicit_warning_acceptance(self):
        response = self.client.get("/help")
        html = response.data.decode("utf-8")
        self.assertIn("providerWrap.hidden=local", html)
        self.assertIn("providerWrap.style.display=local?'none':'grid'", html)
        self.assertIn("aiMode.addEventListener('change'", html)
        self.assertIn("acceptLocalAi", html)

    def test_ai_options_endpoint_requires_login(self):
        anonymous = self.app.test_client()
        response = anonymous.get("/api/help/ai/options")
        self.assertEqual(response.status_code, 401)

    def test_role_permissions_gate_mutating_actions(self):
        self.assertTrue(MODULE._role_allows_action("Owner", "send_email"))
        self.assertFalse(MODULE._role_allows_action("Admin", "send_email"))
        self.assertTrue(MODULE._role_allows_action("Admin", "mod_install"))
        self.assertTrue(MODULE._role_allows_action("Moderator", "player_action"))
        self.assertFalse(MODULE._role_allows_action("Moderator", "file_save"))

    def test_dashboard_url_is_taken_from_owner_configuration(self):
        response = self.client.get("/api/help/dashboard-url")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["dashboard_url"], "https://owner.umn.internal")

    def test_action_approval_requires_server_issued_token(self):
        response = self.client.post("/api/help/approve", json={"token":"forged"})
        self.assertEqual(response.status_code, 409)

    def test_deny_requires_server_issued_token(self):
        response = self.client.post("/api/help/deny", json={"token":"forged"})
        self.assertEqual(response.status_code, 409)


if __name__ == "__main__":
    unittest.main()
