import importlib.util
import pathlib
import tempfile
import time
import unittest
from unittest.mock import patch

from flask import Flask


ROOT = pathlib.Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("umn_financial_checkout_route_test", ROOT / "website-hosting" / "umn_financial.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class UMNCheckoutRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root_patch = patch.object(MODULE, "ROOT", pathlib.Path(self.temp.name))
        self.root_patch.start()
        self.app = Flask(__name__)
        self.app.secret_key = "test-umn-checkout-routes"
        self.app.testing = True
        self.app.register_blueprint(MODULE.bp)
        self.client = self.app.test_client()
        self.owner = "checkout-route-owner"
        self.token = "A" * 40
        self.order_id = "UMN-ORDER-" + "B" * 20
        now = int(time.time())
        with self.app.app_context():
            conn = MODULE.db()
            conn.execute(
                "INSERT INTO orders VALUES(?,?,?,?,?,?,?,?,?,?)",
                (self.order_id, self.owner, "FULL", 1, "[]", 3000, "PENDING",
                 "UMN-INV-" + "C" * 18, now, None),
            )
            conn.execute(
                "INSERT INTO checkout VALUES(?,?,?,?,?)",
                (MODULE.mac(self.token), self.order_id, self.owner, now + 600, "OPEN"),
            )
            conn.commit()
            conn.close()
        with self.client.session_transaction(base_url="https://checkout.api.umn.internal") as state:
            state["username"] = self.owner
            state["csrf"] = "checkout-route-csrf"

    def tearDown(self):
        self.root_patch.stop()
        self.temp.cleanup()

    def test_secure_checkout_page_renders_owner_auth_flow(self):
        response = self.client.get(
            "/checkout/payment/session/" + self.token,
            base_url="https://checkout.api.umn.internal",
        )
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        page = response.get_data(as_text=True)
        self.assertIn("Pay Securely", page)
        self.assertIn("Verific conexiunea securizată UMN Auth", page)
        self.assertIn("popupNotice", page)
        self.assertIn("auth.api.umn.internal:8443", page)
        self.assertIn("15 secunde", page)
        self.assertIn("finance\\/password", page)
        self.assertIn("/api/finance/reauth/complete", page)
        self.assertIn("umn-finance-password-submit", page)
        self.assertNotIn("prompt(", page)

    def test_bank_card_reveal_page_uses_auth_handoff_without_password_prompt(self):
        with self.client.session_transaction(base_url="https://node.dashboard.umn.internal:8443") as state:
            state["username"] = self.owner
            state["csrf"] = "dashboard-bank-csrf"
        response = self.client.get("/bank", base_url="https://node.dashboard.umn.internal:8443")
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        page = response.get_data(as_text=True)
        self.assertIn("Afișează date", page)
        self.assertIn("startFinanceReauth", page)
        self.assertIn("umn-finance-password-submit", page)
        self.assertNotIn("prompt(", page)

    def test_processing_page_renders_after_checkout_auth_handoff(self):
        response = self.client.get(
            "/checkout/payment/session/" + self.token + "?process=1",
            base_url="https://checkout.api.umn.internal",
        )
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        page = response.get_data(as_text=True)
        self.assertIn("Processing...", page)
        self.assertIn("sessionStorage.getItem", page)
        self.assertIn("Datele de plată nu au putut fi recuperate.", page)


if __name__ == "__main__":
    unittest.main()
