import importlib.util
import pathlib
import tempfile
import time
import unittest
from unittest.mock import patch

from flask import Flask

ROOT = pathlib.Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("umn_financial_ai_credit_test", ROOT / "website-hosting" / "umn_financial.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class UMNAICreditCheckoutTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root_patch = patch.object(MODULE, "ROOT", pathlib.Path(self.temp.name))
        self.root_patch.start()
        self.env_patch = patch.dict(MODULE.os.environ, {"UMN_ACCOUNT_LOGIN": "owner"})
        self.env_patch.start()
        self.app = Flask(__name__)
        self.app.secret_key = "test-umn-ai-credit-checkout"
        self.app.testing = True
        self.app.register_blueprint(MODULE.bp)
        self.client = self.app.test_client()

    def tearDown(self):
        self.env_patch.stop()
        self.root_patch.stop()
        self.temp.cleanup()

    def test_shop_opens_without_handoff_and_expired_shop_tokens_are_ignored(self):
        with self.client.session_transaction(base_url="https://dashboard.umn.internal") as state:
            state["username"] = "owner"
            state["csrf"] = "csrf-test"
        opened = self.client.get("https://dashboard.umn.internal/shop/open")
        self.assertEqual(opened.status_code, 302)
        self.assertEqual(opened.headers["Location"], "https://shop.umn.internal/shop")
        page = self.client.get("https://shop.umn.internal/shop")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"UMN Shop", page.data)
        self.assertIn(b"Autentificare UMN", page.data)
        stale = self.client.get("https://shop.umn.internal/shop?handoff=expired-token&payment=success")
        self.assertEqual(stale.status_code, 303)
        self.assertEqual(stale.headers["Location"], "/shop?payment=success")

    def test_ai_credit_checkout_moves_to_checkout_api_with_one_time_domain_handoff(self):
        token = "A" * 40
        order = {"order_id": "UMN-AICREDIT-" + "B" * 20, "invoice": "UMN-AIINV-" + "C" * 18,
                 "owner_login": "owner", "credits_minor": 100, "charge_minor": 500,
                 "currency": "USD", "charge_currency": "RON", "expires": int(time.time()) + 600}
        def admin_call(method, owner, payload=None, action=""):
            if action.startswith("/ai-credits/handoff/"):
                return {"ok": True, "owner": "owner", "order": order}, 200
            if action.startswith("/ai-credits/order/"):
                return {"ok": True, "order": order}, 200
            raise AssertionError(action)
        with patch.object(MODULE, "admin_finance_call", side_effect=admin_call):
            first = self.client.get("https://shop.umn.internal/ai-credits/open/" + token)
            self.assertEqual(first.status_code, 303)
            checkout_url = first.headers["Location"]
            self.assertTrue(checkout_url.startswith("https://checkout.api.umn.internal/account/buy/ai-credits/" + token + "?handoff="))
            page = self.client.get(checkout_url)
            self.assertEqual(page.status_code, 303)
            page = self.client.get(page.headers["Location"], base_url="https://checkout.api.umn.internal")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Adres", page.data)
        self.assertIn(b"Cod po", page.data)
        self.assertIn(b"Pay Securely", page.data)
    def test_ai_credit_handoff_normalizes_legacy_owner_alias(self):
        token = "H" * 40
        with patch.dict(MODULE.os.environ, {"UMN_ACCOUNT_LOGIN": "canonical-owner"}):
            with self.client.session_transaction(base_url="https://shop.umn.internal") as state:
                state["username"] = "owner"
                state["owner_2fa_verified"] = True
            def admin_call(method, owner, payload=None, action=""):
                if action == "/ai-credits/handoff/" + token:
                    return {"ok": True, "owner": "canonical-owner"}, 200
                if action == "/ai-credits/order/" + token:
                    return {"ok": True, "order": {"order_id": "ORDER-1", "invoice": "INV-1",
                             "owner_login": "canonical-owner", "credits_minor": 100,
                             "charge_minor": 500, "expires": int(time.time()) + 600}}, 200
                raise AssertionError(action)
            with patch.object(MODULE, "admin_finance_call", side_effect=admin_call):
                response = self.client.get("https://shop.umn.internal/ai-credits/open/" + token)
                self.assertEqual(response.status_code, 303, response.get_data(as_text=True))
                self.assertTrue(response.headers["Location"].startswith(
                    "https://checkout.api.umn.internal/account/buy/ai-credits/" + token + "?handoff="))
                checkout_url = response.headers["Location"]
                page = self.client.get(checkout_url)
                self.assertEqual(page.status_code, 303)
                page = self.client.get(page.headers["Location"], base_url="https://checkout.api.umn.internal")
                self.assertEqual(page.status_code, 200, page.get_data(as_text=True))
                with self.client.session_transaction(base_url="https://checkout.api.umn.internal") as state:
                    self.assertEqual(state["username"], "canonical-owner")
                    self.assertEqual(state["umn_finance_owner_handoff_verified"], "canonical-owner")
    def test_ai_credit_payment_validates_billing_address_and_debits_virtual_card(self):
        owner = "owner"
        card_owner = "friend"
        card_id = "UMN-CARD-" + "A" * 18
        pan = "4242424242424242"
        cvv = "123"
        expiry_month = 12
        expiry_year = MODULE.datetime.now(MODULE.timezone.utc).year + 2
        with self.app.app_context():
            conn = MODULE.db()
            conn.execute(
                "INSERT INTO cards(card_id,owner,network,pan_digest,last4,exp_month,exp_year,cvv_digest,holder,design,status,created,pan_cipher) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (card_id, card_owner, "VISA", MODULE.mac(pan), pan[-4:], expiry_month, expiry_year,
                 MODULE.mac(card_id + ":" + cvv), "UMN Friend", "blue", "ACTIVE", int(time.time()), None),
            )
            conn.execute(
                "INSERT INTO card_shares(card_id,owner,grantee,status,created) VALUES(?,?,?,'ACTIVE',?)",
                (card_id, card_owner, owner, int(time.time())),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM cards WHERE owner=? AND pan_digest=?", (card_owner, MODULE.mac(pan))).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["status"], "ACTIVE")
            self.assertEqual(row["exp_month"], expiry_month)
            self.assertEqual(row["exp_year"], expiry_year)
            self.assertEqual(row["cvv_digest"], MODULE.mac(card_id + ":" + cvv))
            self.assertTrue(MODULE.luhn(pan))
            conn.close()
        order = {"order_id": "UMN-AICREDIT-" + "B" * 20, "invoice": "UMN-AIINV-" + "C" * 18,
                 "owner_login": owner, "credits_minor": 100, "charge_minor": 500,
                 "currency": "USD", "charge_currency": "RON", "expires": int(time.time()) + 600}
        calls = []
        def admin_call(method, who, payload=None, action=""):
            calls.append((method, who, action, payload))
            if action.startswith("/ai-credits/order/"):
                return {"ok": True, "order": order}, 200
            if action.endswith("/debit"):
                debit_calls = [x for x in calls if x[2].endswith("/debit")]
                if len(debit_calls) == 1:
                    return {"ok": False, "error": "temporary_persistence_unavailable"}, 503
                return {"ok": True, "debited": True, "reference": "UMN-AI-CREDITS-" + order["order_id"]}, 200
            if action == "/ai-credits/purchase":
                return {"ok": True, "status": "PAID", "purchased_balance_minor": 100}, 200
            if action == "/ai-credits/declined":
                return {"ok": True, "status": "DECLINED"}, 200
            raise AssertionError(action)
        with self.client.session_transaction(base_url="https://shop.umn.internal") as state:
            state["username"] = owner
            state["csrf"] = "csrf-test"
            state["owner_finance_reauth_until"] = int(time.time()) + 300
        payload = {
            "holder": "UMN Owner", "number": pan, "month": expiry_month,
            "year": expiry_year, "cvv": cvv,
            "billing_address": {"name": "Owner", "street": "Test 1", "city": "Piatra Neamt",
                                "region": "Neamt", "postal_code": "610000", "country": "Romania"},
        }
        with patch.object(MODULE, "admin_finance_call", side_effect=admin_call):
            response = self.client.post(
                "/api/account/buy/ai-credits/" + "D" * 40,
                json=payload, headers={"X-CSRF-Token": "csrf-test"},
                base_url="https://shop.umn.internal",
            )
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["status"], "PAID")
        self.assertIn("https://api.umn.internal:8443/account/ai/billing-and-usage",
                      response.get_json()["billing_return_url"])
        self.assertEqual([x[2] for x in calls], [
            "/ai-credits/order/" + "D" * 40, "/cards/" + card_id + "/debit",
            "/cards/" + card_id + "/debit", "/ai-credits/purchase"
        ])
        self.assertEqual(calls[1][3]["reference"], calls[2][3]["reference"],
                         "A retry must reuse the same idempotency reference to prevent double debit.")
        self.assertEqual(calls[1][1], card_owner, "The friend's card must be debited from the cardholder account.")
        self.assertEqual(calls[-1][1], owner, "The purchased AI credits must still belong to the buyer.")
        self.assertEqual(calls[-1][3]["billing_address"]["postal_code"], "610000")


    def test_card_owner_can_share_and_revoke_a_card(self):
        card_id = "UMN-CARD-SHARE-TEST"
        pan = "4242424242424242"
        with self.app.app_context():
            conn = MODULE.db()
            conn.execute(
                "INSERT INTO cards(card_id,owner,network,pan_digest,last4,exp_month,exp_year,cvv_digest,holder,design,status,created,pan_cipher) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (card_id, "owner", "VISA", MODULE.mac(pan), pan[-4:], 12, 2030,
                 MODULE.mac(card_id + ":123"), "Owner", "blue", "ACTIVE", int(time.time()), None),
            )
            conn.commit()
            conn.close()
        with self.client.session_transaction(base_url="https://shop.umn.internal") as state:
            state["username"] = "owner"
            state["csrf"] = "csrf-test"
        with self.app.app_context():
            pass
        grant = self.client.post(
            "/api/bank/cards/" + card_id + "/share", json={"username": "friend", "enabled": True},
            headers={"X-CSRF-Token": "csrf-test"}, base_url="https://shop.umn.internal",
        )
        self.assertEqual(grant.status_code, 200, grant.get_json())
        with self.app.app_context():
            conn = MODULE.db()
            card = conn.execute("SELECT * FROM cards WHERE card_id=?", (card_id,)).fetchone()
            self.assertTrue(MODULE.card_share_authorized(conn, card, "friend"))
            conn.close()
        revoke = self.client.post(
            "/api/bank/cards/" + card_id + "/share", json={"username": "friend", "enabled": False},
            headers={"X-CSRF-Token": "csrf-test"}, base_url="https://shop.umn.internal",
        )
        self.assertEqual(revoke.status_code, 200, revoke.get_json())
        with self.app.app_context():
            conn = MODULE.db()
            card = conn.execute("SELECT * FROM cards WHERE card_id=?", (card_id,)).fetchone()
            self.assertFalse(MODULE.card_share_authorized(conn, card, "friend"))
            conn.close()
    def test_processing_page_keeps_result_visible_and_never_silently_closes_popup(self):
        page = MODULE.AI_CREDIT_PROCESSING
        self.assertIn("aria-live", page)
        self.assertIn("Plata a fost confirmată", page)
        self.assertIn("Nu am putut confirma plata", page)
        self.assertIn("HTTP ", page)
        self.assertIn("reauth_required", page)
        self.assertIn("Billing and Usage", page)
        self.assertIn("https://api.umn.internal:8443/account/ai/billing-and-usage", page)
        self.assertNotIn("https://api.umn.internal/account/ai/billing-and-usage", page)
        self.assertNotIn("window.close()", page)
        self.assertNotIn("window.opener.location.assign", page)



if __name__ == "__main__":
    unittest.main()
