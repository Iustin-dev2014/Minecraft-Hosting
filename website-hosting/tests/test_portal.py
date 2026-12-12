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
        self.app.secret_key = "test-only-secret-for-umn-financial-tests-2026"
        self.app.testing = True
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

    def test_hosting_owner_session_maps_to_admin_account_login(self):
        from flask import session
        with self.app.test_request_context("/"):
            session["username"] = "owner"
            with patch.dict(os.environ, {"UMN_ACCOUNT_LOGIN": "Iustin-dev2014"}):
                self.assertEqual(portal._umn_financial_module.who(), "Iustin-dev2014")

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



    def test_bank_requires_owner_session_and_creates_no_automatic_balance(self):
        response = self.client.get("/api/bank/overview")
        self.assertEqual(response.status_code, 401)
        self.login()
        with patch.object(portal._umn_financial_module, "admin_finance_call") as admin_call:
            response = self.client.get("/api/bank/overview")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertIsNone(data["institution"])
        self.assertIsNone(data["account"])
        self.assertEqual(data["mode"], "UMN_INTERNAL_SIMULATION")
        admin_call.assert_not_called()

    def test_hosting_bank_navigation_uses_valid_same_origin_link(self):
        workflow = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "hosting-V1.19-umn.yml"
        source = workflow.read_text(encoding="utf-8")
        self.assertIn('id="navBank" onclick="window.location.assign(\'/bank\')"', source)
        self.assertNotIn("window.location.href=\\\\'/bank", source)

    def test_bank_setup_remains_visible_without_javascript(self):
        self.login()
        response = self.client.get("/bank")
        page = response.get_data(as_text=True)
        self.assertIn('id="setup" class="panel"', page)
        self.assertNotIn('id="setup" class="panel hidden"', page)

    def test_bank_page_renders_interactive_setup_and_card_studio(self):
        self.login()
        response = self.client.get("/bank")
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        for marker in ("UMN Banking", "id=\"setup\"", "Create Bank",
                       "Create Card · Card Studio", "Looks Good", "createBank()", "createCard()"):
            self.assertIn(marker, page)

    def test_bank_creation_and_virtual_card_issue_are_owner_scoped(self):
        self.login()
        with self.client.session_transaction() as state:
            state["csrf"] = "test-csrf-token"
        headers = {"X-CSRF-Token": "test-csrf-token"}
        payload = {"name":"Test Digital Bank","legal_name":"Test Digital Bank SRL",
                   "description":"Bancă internă de test","country":"Romania",
                   "website":"https://bank.example.umn.internal","contact_email":"bank@example.umn.internal"}
        created = self.client.post("/api/bank/create", json=payload, headers=headers)
        self.assertEqual(created.status_code, 201)
        duplicate = self.client.post("/api/bank/create", json=payload, headers=headers)
        self.assertEqual(duplicate.status_code, 409)
        with patch.object(portal._umn_financial_module, "admin_finance_call", return_value=({"balance_minor": 0}, 201)):
            issued = self.client.post("/api/bank/cards", json={"network":"VISA","holder":"TEST HOLDER",
                 "design":{"color":"#123456","text":"UMN"}}, headers=headers)
        self.assertEqual(issued.status_code, 201)
        card = issued.get_json()["card"]
        self.assertTrue(card["number"].endswith(card["last4"]))
        self.assertIn("••••", card["number"])
        self.assertEqual(card["cvv"], "•••")
        with patch.object(portal._umn_financial_module, "admin_finance_call", return_value=({"balance_minor": 0}, 200)):
            overview = self.client.get("/api/bank/overview").get_json()
        self.assertEqual(overview["account"]["balance_minor"], 0)
        self.assertEqual(overview["cards"][0]["last4"], card["number"][-4:])

    def test_virtual_card_reveal_requires_verified_identity_and_returns_cvv(self):
        self.login()
        with self.client.session_transaction() as state:
            state["csrf"] = "test-csrf-token"
            state["owner_2fa_verified"] = True
            state["owner_finance_reauth_until"] = 9999999999
        headers = {"X-CSRF-Token": "test-csrf-token"}
        payload = {"name":"Reveal Bank","legal_name":"Reveal Bank SRL","description":"Test",
                   "country":"Romania","website":"","contact_email":""}
        self.client.post("/api/bank/create", json=payload, headers=headers)
        with patch.object(portal._umn_financial_module, "admin_finance_call", return_value=({"balance_minor": 0}, 201)):
            issued = self.client.post("/api/bank/cards", json={"network":"MASTERCARD","holder":"TEST HOLDER",
                 "design":{"color":"#123456","text":"UMN"}}, headers=headers)
        self.assertEqual(issued.status_code, 201)
        card_id = issued.get_json()["card"]["id"]
        revealed = self.client.post(f"/api/bank/cards/{card_id}/reveal", json={}, headers=headers)
        self.assertEqual(revealed.status_code, 200)
        self.assertEqual(len(revealed.get_json()["card"]["cvv"]), 3)
        self.assertTrue(revealed.get_json()["card"]["number"].startswith(("51","52","53","54","55")))

    def test_shop_payment_uses_admin_debit_and_fulfills_official_license(self):
        self.login()
        with self.client.session_transaction() as state:
            state["csrf"] = "test-csrf-token"
            state["owner_2fa_verified"] = True
            state["owner_finance_reauth_until"] = 9999999999
        headers = {"X-CSRF-Token": "test-csrf-token"}
        bank = {"name":"Payment Bank","legal_name":"Payment Bank SRL","description":"Test",
                "country":"Romania","website":"","contact_email":""}
        self.client.post("/api/bank/create", json=bank, headers=headers)
        with patch.object(portal._umn_financial_module, "admin_finance_call", return_value=({"balance_minor": 0}, 201)):
            issued = self.client.post("/api/bank/cards", json={"network":"VISA","holder":"TEST HOLDER",
                 "design":{"color":"#123456","text":"UMN"}}, headers=headers)
        self.assertEqual(issued.status_code, 201)
        card_id = issued.get_json()["card"]["id"]
        details = self.client.post(f"/api/bank/cards/{card_id}/reveal", json={}, headers=headers).get_json()["card"]
        order = self.client.post("/api/shop/orders", json={"plan":"FULL","months":1,"features":[]}, headers=headers).get_json()
        token = order["checkout_path"].split("?", 1)[0].rsplit("/", 1)[-1]
        calls = []
        def admin_call(method, owner, payload=None, action=""):
            calls.append((method, action, payload))
            if action == "/fulfill":
                return {"license_id":"official-license-test","expires":1999999999}, 201
            if action.endswith("/debit"):
                return {"balance_minor":0,"debited":True}, 200
            return {"balance_minor":0}, 201
        payment = {"number":details["number"],"month":details["expiry_month"],
                   "year":details["expiry_year"],"cvv":details["cvv"]}
        with patch.object(portal._umn_financial_module, "admin_finance_call", side_effect=admin_call):
            response = self.client.post(f"/api/checkout/payment/{token}", json=payment, headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["license_id"], "official-license-test")
        self.assertEqual([x[1] for x in calls], ["/cards/"+card_id+"/debit", "/fulfill"])
        self.assertEqual(calls[0][2]["amount_minor"], 3000)

    def test_bank_card_reveal_uses_umN_auth_instead_of_unconditional_password_prompt(self):
        self.login()
        page = self.client.get("/bank").get_data(as_text=True)
        self.assertIn("/api/finance/reauth/start", page)
        self.assertIn("auth.api.umn.internal:8443", page)
        self.assertNotIn("prompt('Confirmă parola Owner pentru afișarea datelor cardului", page)

    def test_shop_uses_cart_before_checkout_and_minimal_processing_page(self):
        self.login()
        page = self.client.get("/shop").get_data(as_text=True)
        self.assertIn("🛒 Coș", page)
        self.assertIn("Adaugă în coș", page)
        self.assertIn("Continue to Checkout", page)
        self.assertNotIn("Proceed to Checkout", page)
        self.assertIn("window.open('about:blank','_blank')", portal._umn_financial_module.SHOP)
        self.assertIn("checkoutTab.location.replace(d.checkout_path)", portal._umn_financial_module.SHOP)
        finance_source = (Path(__file__).resolve().parents[1] / "umn_financial.py").read_text(encoding="utf-8")
        self.assertIn('checkout_path="https://checkout.api.umn.internal/checkout/payment/session/"+token+"?handoff="+handoff', finance_source)
        self.assertIn("u.searchParams.set('parent_origin',location.origin)", portal._umn_financial_module.CHECKOUT)
        self.assertIn("event.source!==financePopup", portal._umn_financial_module.CHECKOUT)
        self.assertNotIn("https://api.umn.internal:8443/processing/", portal._umn_financial_module.CHECKOUT)
        processing = portal._umn_financial_module.PROCESSING_CONTINUE
        self.assertIn("setTimeout(resolve,5000)", processing)
        self.assertIn("/api/checkout/payment/", processing)
        self.assertIn("const state=declined?", processing)
        self.assertIn("payment='+state", processing)
        checkout = self.client.get("/checkout/payment/session/" + "A" * 48)
        self.assertNotIn("Processing...", checkout.get_data(as_text=True))

    def test_old_user_demo_credit_endpoint_is_removed(self):
        self.login()
        response = self.client.post("/api/bank/demo-credit", json={})
        self.assertEqual(response.status_code, 404)

    def test_shop_requires_owner_session_and_valid_custom_features(self):
        self.login()
        with self.client.session_transaction() as state:
            state["csrf"] = "test-csrf-token"
        headers = {"X-CSRF-Token":"test-csrf-token"}
        invalid = self.client.post("/api/shop/orders", json={"plan":"CUSTOM","months":1,"features":["made_up"]}, headers=headers)
        self.assertEqual(invalid.status_code, 400)
        valid = self.client.post("/api/shop/orders", json={"plan":"FULL","months":2,"features":[]}, headers=headers)
        self.assertEqual(valid.status_code, 201)
        self.assertEqual(valid.get_json()["amount_minor"], 6000)
        self.assertIn("/checkout/payment/session/", valid.get_json()["checkout_path"])

if __name__ == "__main__":
    unittest.main()
