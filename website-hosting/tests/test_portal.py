import importlib.util
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

PORTAL_PATH = Path(__file__).resolve().parents[1] / "portal.py"
SPEC = importlib.util.spec_from_file_location("umn_website_portal_test", PORTAL_PATH)
portal = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(portal)


class WebsitePortalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.previous_cwd = os.getcwd()
        os.chdir(self.temp.name)
        from flask import Flask
        self.app = Flask(__name__)
        self.app.secret_key = "test-only-secret"
        self.app.register_blueprint(portal.bp)
        self.client = self.app.test_client()

    def tearDown(self):
        os.chdir(self.previous_cwd)
        self.temp.cleanup()

    def login(self, mailbox_verified=False):
        with self.client.session_transaction() as state:
            state["username"] = "owner-test"
            if mailbox_verified:
                state["umn_mailbox_verified"] = True

    def test_browser_boolean_cannot_claim_mailbox_verification(self):
        self.login()
        response = self.client.post("/api/website/trial", json={"mailbox_verified": True})
        self.assertEqual(response.status_code, 503)

    def test_license_redeem_uses_admin_authority_and_rejects_reuse(self):
        self.login()
        claims = {"license_id": "license-test", "kind": "trial", "expires": 1999999999,
                  "features": ["Editor"], "max_sites": 1}
        with patch.object(portal, "_admin_request") as admin:
            admin.side_effect = [
                {"license": "1234567890123456789012345", "expires": 1999999999,
                 "days": 14, "features": ["Editor"]},
                claims,
                RuntimeError("license_already_used"),
            ]
            issued = self.client.post("/api/website/trial", json={})
            self.assertEqual(issued.status_code, 201)
            key = issued.get_json()["license"]
            first = self.client.post("/api/website/redeem", json={"license": key[:5] + "-" + key[5:10] + "-" + key[10:15] + "-" + key[15:20] + "-" + key[20:]})
            second = self.client.post("/api/website/redeem", json={"license": key})
            self.assertEqual(first.status_code, 200)
            self.assertEqual(second.status_code, 402)

    def test_html_allowlist_removes_active_content_and_unsafe_urls(self):
        cleaned = portal._safe_html(
            '<h1 onclick="alert(1)">Hello</h1><script>alert(2)</script>'
            '<a href="javascript:alert(3)">bad</a>'
            '<a href="https://example.com">safe</a>'
        )
        self.assertIn("<h1>Hello</h1>", cleaned)
        self.assertNotIn("script", cleaned.lower())
        self.assertNotIn("onclick", cleaned.lower())
        self.assertNotIn("javascript:", cleaned.lower())
        self.assertIn('href="https://example.com"', cleaned)

    def test_html_images_survive_safe_allowlist(self):
        cleaned = portal._safe_html('<img src="https://example.com/image.jpg" alt="Example">')
        self.assertIn('<img', cleaned)
        self.assertIn('src="https://example.com/image.jpg"', cleaned)
        self.assertIn('alt="Example"', cleaned)

    def test_trial_catalog_has_25_simple_features_and_disables_advanced(self):
        self.login()
        with patch.object(portal, "_sync_remote_state", return_value={"licenses": [], "sites": []}):
            response = self.client.get("/api/website/catalog")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(len(data["simple"]), 25)
        self.assertEqual(len(data["advanced"]), 25)
        self.assertEqual(len(data["trial_features"]), 25)
        self.assertTrue(set(data["trial_features"]).issubset(set(data["simple"])))
        self.assertFalse(set(data["trial_features"]) & set(data["advanced"]))

    def test_html_size_limit(self):
        self.assertIsNone(portal._safe_html("x" * 400001))



    def test_bank_requires_owner_session_and_creates_private_account(self):
        response = self.client.get("/api/bank/overview")
        self.assertEqual(response.status_code, 401)
        self.login()
        response = self.client.get("/api/bank/overview")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["account"]["id"].startswith("UMN-"))
        self.assertEqual(data["account"]["balance_minor"], 0)
        self.assertEqual(data["mode"], "UMN_INTERNAL_SANDBOX")

    def test_bank_demo_credit_is_one_time_and_test_card_can_be_blocked(self):
        self.login()
        credit = self.client.post("/api/bank/demo-credit", json={})
        self.assertEqual(credit.status_code, 200)
        repeated = self.client.post("/api/bank/demo-credit", json={})
        self.assertEqual(repeated.status_code, 409)
        issued = self.client.post("/api/bank/cards", json={"network": "VISA"})
        self.assertEqual(issued.status_code, 201)
        card = issued.get_json()["card"]
        self.assertEqual(card["number"], "4111111111111111")
        self.assertEqual(card["mode"], "TEST ONLY")
        blocked = self.client.post("/api/bank/cards/block", json={"card_id": card["id"]})
        self.assertEqual(blocked.status_code, 200)
        overview = self.client.get("/api/bank/overview").get_json()
        self.assertEqual(overview["cards"][0]["status"], "BLOCKED")

    def test_bank_license_checkout_debits_internal_test_balance(self):
        self.login()
        self.client.post("/api/bank/demo-credit", json={})
        paid = self.client.post("/api/bank/license/checkout", json={})
        self.assertEqual(paid.status_code, 200)
        data = paid.get_json()
        self.assertEqual(data["charged_minor"], 1000)
        self.assertEqual(data["status"], "ACTIVE")
        self.assertTrue(data["test_address"].startswith("UMN-TEST://invoice/"))
        overview = self.client.get("/api/bank/overview").get_json()
        self.assertEqual(overview["account"]["balance_minor"], 99000)

if __name__ == "__main__":
    unittest.main()
