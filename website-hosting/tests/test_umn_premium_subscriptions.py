import importlib.util
import pathlib
import tempfile
import time
import unittest
from unittest.mock import patch

from flask import Flask

ROOT = pathlib.Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "umn_premium_subscription_test", ROOT / "website-hosting" / "umn_financial.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class UMNPremiumSubscriptionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root_patch = patch.object(MODULE, "ROOT", pathlib.Path(self.temp.name))
        self.root_patch.start()
        self.env_patch = patch.dict(MODULE.os.environ, {"UMN_ACCOUNT_LOGIN": "premium-owner"})
        self.env_patch.start()
        self.app = Flask(__name__)
        self.app.secret_key = "premium-subscription-test"
        self.app.testing = True
        self.app.register_blueprint(MODULE.bp)
        self.client = self.app.test_client()
        self.owner = "premium-owner"
        self.card_id = "UMN-CARD-" + "A" * 18
        now = int(time.time())
        with self.app.app_context():
            conn = MODULE.db()
            conn.execute(
                "INSERT INTO institutions VALUES(?,?,?,?,?,?,?,?,?,?)",
                (self.owner, "UMN-BANK-TEST", "Test Bank", "Test Bank SRL", "", "RO",
                 "RON", "", "", now),
            )
            conn.execute(
                "INSERT INTO cards(card_id,owner,network,pan_digest,last4,exp_month,exp_year,cvv_digest,holder,design,status,created,pan_cipher) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (self.card_id, self.owner, "VISA", "digest", "4242", 12, 2035,
                 "cvv-digest", "Premium Owner", "{}", "ACTIVE", now, None),
            )
            conn.commit()
            conn.close()
        with self.client.session_transaction(base_url="https://shop.umn.internal") as state:
            state["username"] = self.owner
            state["csrf"] = "premium-csrf"
            state["owner_finance_reauth_until"] = now + 600

    def tearDown(self):
        self.env_patch.stop()
        self.root_patch.stop()
        self.temp.cleanup()

    def test_shop_displays_all_four_um_n_max_bonus_features(self):
        response = self.client.get("/shop/subscriptions", base_url="https://shop.umn.internal")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        for feature in ("Priority Engine", "Memory Vault", "Automation Core", "Secret Chat Mode",
                        "Qwen3-4B", "Gemma 4 E2B"):
            self.assertIn(feature, html)

    def test_max_checkout_accepts_max_plan_and_uses_double_price(self):
        response = self.client.post(
            "/api/subscriptions/checkout", json={"plan": "max_monthly"},
            headers={"X-CSRF-Token": "premium-csrf"},
            base_url="https://shop.umn.internal",
        )
        self.assertEqual(response.status_code, 201, response.get_json())
        token = response.get_json()["checkout_path"].split("/subscriptions/checkout/", 1)[1].split("?", 1)[0]
        with self.app.app_context():
            conn = MODULE.db()
            row = conn.execute(
                "SELECT plan,amount_minor FROM subscription_checkouts WHERE token_hash=?",
                (MODULE.mac(token),),
            ).fetchone()
            conn.close()
        self.assertEqual(row["plan"], "max_monthly")
        self.assertEqual(row["amount_minor"], MODULE.MAX_MONTHLY_MINOR)
        self.assertEqual(MODULE.MAX_TOKENS, 2_000_000)
        self.assertEqual(MODULE.MAX_MESSAGES, 100_000)
        self.assertEqual(MODULE.MAX_PROCESSING, 6_000_000)

    def test_legacy_direct_subscription_endpoint_is_disabled(self):
        calls = []
        with patch.object(MODULE, "admin_finance_call", side_effect=lambda *a, **k: calls.append((a, k))):
            response = self.client.post(
                "/api/subscriptions/subscribe",
                json={"plan": "monthly", "card_id": self.card_id},
                headers={"X-CSRF-Token": "premium-csrf"},
                base_url="https://shop.umn.internal",
            )
        self.assertEqual(response.status_code, 410, response.get_json())
        self.assertEqual(calls, [])

    def test_annual_cancel_credits_virtual_balance_once(self):
        now = int(time.time())
        sid = "UMN-PREMIUM-" + "B" * 20
        with self.app.app_context():
            conn = MODULE.db()
            conn.execute(
                """INSERT INTO subscriptions(subscription_id,owner,plan,card_id,status,amount_minor,started_at,
                period_start,period_end,next_charge_at,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (sid, self.owner, "annual", self.card_id, "ACTIVE", 69110, now - 60 * 86400,
                 now - 60 * 86400, now + 305 * 86400, now + 305 * 86400, now - 60 * 86400, now),
            )
            conn.commit()
            conn.close()
        calls = []
        def finance(method, owner, payload=None, action=""):
            calls.append((method, owner, payload, action))
            return {"ok": True, "credited": True, "balance_minor": 57591}, 201
        with patch.object(MODULE, "admin_finance_call", side_effect=finance):
            response = self.client.post(
                "/api/subscriptions/cancel", json={},
                headers={"X-CSRF-Token": "premium-csrf"},
                base_url="https://shop.umn.internal",
            )
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(calls[0][3], "/credit")
        self.assertGreater(response.get_json()["virtual_refund_minor"], 0)
        with self.app.app_context():
            conn = MODULE.db()
            row = conn.execute("SELECT status FROM subscriptions WHERE subscription_id=?", (sid,)).fetchone()
            conn.close()
        self.assertEqual(row["status"], "CANCELLED")

    def test_monthly_renewal_carries_unused_quotas_forward(self):
        now = int(time.time())
        sid = "UMN-PREMIUM-" + "C" * 20
        with self.app.app_context():
            conn = MODULE.db()
            conn.execute(
                """INSERT INTO subscriptions(subscription_id,owner,plan,card_id,status,amount_minor,started_at,
                period_start,period_end,next_charge_at,carry_tokens,carry_messages,carry_processing,
                allowance_tokens,allowance_messages,allowance_processing,used_tokens,used_messages,used_processing,
                created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (sid, self.owner, "monthly", self.card_id, "ACTIVE", 7199, now - 30 * 86400,
                 now - 30 * 86400, now - 1, now - 1, 100, 4, 8, 1000000, 10000, 600000,
                 200, 3, 10, now - 30 * 86400, now - 30 * 86400),
            )
            conn.commit()
            conn.close()
        with self.app.app_context(), patch.object(
            MODULE, "admin_finance_call", return_value=({"ok": True}, 200)
        ):
            self.assertTrue(MODULE._renew_premium_once())
        with self.app.app_context():
            conn = MODULE.db()
            row = conn.execute("SELECT * FROM subscriptions WHERE subscription_id=?", (sid,)).fetchone()
            conn.close()
        self.assertEqual(row["status"], "ACTIVE")
        self.assertEqual(row["carry_tokens"], 999900)
        self.assertEqual(row["carry_messages"], 10001)
        self.assertEqual(row["carry_processing"], 599998)
        self.assertEqual(row["used_tokens"], 0)
        self.assertEqual(row["used_messages"], 0)
        self.assertEqual(row["used_processing"], 0)


    def test_checkout_collects_billing_details_before_um_n_bank_payment(self):
        with patch.object(MODULE, "admin_finance_call", return_value=({"ok": True}, 200)):
            response = self.client.post(
                "/api/subscriptions/checkout", json={"plan": "monthly"},
                headers={"X-CSRF-Token": "premium-csrf"},
                base_url="https://shop.umn.internal",
            )
        self.assertEqual(response.status_code, 201, response.get_json())
        checkout_url = response.get_json()["checkout_path"]
        first = self.client.get(checkout_url)
        self.assertEqual(first.status_code, 303)
        page = self.client.get(first.headers["Location"], base_url="https://checkout.api.umn.internal")
        self.assertEqual(page.status_code, 200, page.get_data(as_text=True))
        self.assertIn(b"Date de facturare", page.data)
        self.assertIn(b"Date card virtual UMN", page.data)
        self.assertIn(b"cardNumber", page.data)
        self.assertIn(b"Pay Securely", page.data)

    def test_checkout_form_script_binds_controls_and_validates_auth_paths_without_regex_slash_escapes(self):
        template = MODULE.PREMIUM_CHECKOUT
        self.assertIn("const premiumPay=document.getElementById('premiumPay')", template)
        self.assertIn("premiumPay.addEventListener('submit'", template)
        self.assertIn("parts[2]!=='2fa'", template)
        self.assertIn("parts[2]!=='password'", template)
        self.assertIn("/stage-payment", template)
        self.assertNotIn("sessionStorage.setItem(storageKey", template)
        self.assertIn("card_last4:payment.number.slice(-4)", template)
        self.assertIn("UMN Bank le va verifica numai la confirmarea finală", template)
        self.assertIn("/staged-payment", MODULE.PREMIUM_ACTIVATION)
        self.assertNotIn("sessionStorage.removeItem(storageKey)", MODULE.PREMIUM_ACTIVATION)
        self.assertIn("body:JSON.stringify(payment)", MODULE.PREMIUM_ACTIVATION)
        self.assertNotIn("^\\\\\\\\/account", template)

    def test_checkout_defers_card_verification_until_final_activation_and_never_debits_early(self):
        token = "z" * 48
        now = int(time.time())
        with self.app.app_context():
            pan = MODULE.newpan("VISA")
            cvv = MODULE.cvv_for(self.card_id)
            wrong_cvv = "000" if cvv != "000" else "111"
            conn = MODULE.db()
            conn.execute(
                "UPDATE cards SET pan_digest=?,cvv_digest=? WHERE card_id=?",
                (MODULE.mac(pan), MODULE.mac(self.card_id + ":" + cvv), self.card_id),
            )
            conn.execute(
                "INSERT INTO subscription_checkouts(token_hash,owner,plan,amount_minor,expires,status,created_at) VALUES(?,?,?,?,?,'OPEN',?)",
                (MODULE.mac(token), self.owner, "annual", 69110, now + 900, now),
            )
            conn.commit()
            conn.close()
        calls = []
        def finance(method, owner, payload=None, action=""):
            calls.append((method, owner, payload, action))
            return {"ok": True, "website_hosting_full": True}, 200
        billing = {
            "name": "Premium Owner", "street": "Strada Test 1", "city": "Piatra Neamț",
            "region": "Neamț", "postal_code": "610000", "country": "România",
        }
        payment = {"card_holder": "Premium Owner", "number": pan, "month": 12,
                   "year": 2035, "cvv": cvv}
        with self.client.session_transaction(base_url="https://checkout.api.umn.internal") as state:
            state["username"] = self.owner
            state["csrf"] = "premium-csrf"
            state["owner_finance_reauth_until"] = now + 600
        with patch.object(MODULE, "admin_finance_call", side_effect=finance):
            prepared = self.client.post(
                "/api/subscriptions/checkout/" + token + "/pay",
                json={"card_holder": "Premium Owner", "card_last4": "9999",
                      "billing_address": billing},
                headers={"X-CSRF-Token": "premium-csrf"},
                base_url="https://checkout.api.umn.internal",
            )
            self.assertEqual(prepared.status_code, 200, prepared.get_json())
            self.assertEqual(prepared.get_json()["status"], "AUTHORIZED")
            self.assertEqual(calls, [])
            with self.app.app_context():
                conn = MODULE.db()
                checkout = conn.execute(
                    "SELECT status,billing_json FROM subscription_checkouts WHERE token_hash=?",
                    (MODULE.mac(token),),
                ).fetchone()
                count = conn.execute("SELECT COUNT(*) FROM subscriptions WHERE owner=?", (self.owner,)).fetchone()[0]
                conn.close()
            self.assertEqual(checkout["status"], "AUTHORIZED")
            self.assertEqual(count, 0)
            self.assertNotIn(pan, checkout["billing_json"])
            self.assertNotIn(cvv, checkout["billing_json"])
            staged = self.client.post(
                "/api/subscriptions/checkout/" + token + "/stage-payment",
                json=payment,
                headers={"X-CSRF-Token": "premium-csrf"},
                base_url="https://checkout.api.umn.internal",
            )
            self.assertEqual(staged.status_code, 200, staged.get_json())
            staged_read = self.client.get(
                "/api/subscriptions/checkout/" + token + "/staged-payment",
                base_url="https://checkout.api.umn.internal",
            )
            self.assertEqual(staged_read.status_code, 200, staged_read.get_json())
            self.assertEqual(staged_read.get_json()["payment"]["number"], pan)

            # The wrong CVV is deliberately accepted in step 2 and rejected only
            # after the final activation button invokes UMN Bank validation.
            rejected = self.client.post(
                "/api/subscriptions/checkout/" + token + "/activate",
                json={**payment, "cvv": wrong_cvv},
                headers={"X-CSRF-Token": "premium-csrf"},
                base_url="https://checkout.api.umn.internal",
            )
            self.assertEqual(rejected.status_code, 402, rejected.get_json())
            self.assertIn("CVV-ul", rejected.get_json()["error"])
            self.assertEqual(calls, [])

            activated = self.client.post(
                "/api/subscriptions/checkout/" + token + "/activate",
                json=payment,
                headers={"X-CSRF-Token": "premium-csrf"},
                base_url="https://checkout.api.umn.internal",
            )
        self.assertEqual(activated.status_code, 201, activated.get_json())
        self.assertEqual(activated.get_json()["charged_minor"], 69110)
        self.assertTrue(activated.get_json()["website_hosting_full"])
        self.assertEqual(calls[0][3], "/cards/" + self.card_id + "/debit")
        self.assertEqual(calls[0][2]["amount_minor"], 69110)
        self.assertEqual(calls[1][3], "/subscription/sync-website")
        synced_subscription = calls[1][2]["subscription"]
        self.assertEqual(synced_subscription["subscription_id"], activated.get_json()["subscription_id"])
        self.assertEqual(calls[1][2]["owner"], self.owner)
        self.assertEqual(synced_subscription["status"], "ACTIVE")
        self.assertEqual(synced_subscription["allowance_tokens"], MODULE.PREMIUM_TOKENS)
        self.assertNotIn("billing_json", synced_subscription)
        self.assertNotIn("number", synced_subscription)
        self.assertNotIn("cvv", synced_subscription)
        with self.app.app_context():
            conn = MODULE.db()
            row = conn.execute("SELECT * FROM subscriptions WHERE owner=?", (self.owner,)).fetchone()
            checkout = conn.execute(
                "SELECT status,billing_json FROM subscription_checkouts WHERE token_hash=?",
                (MODULE.mac(token),),
            ).fetchone()
            conn.close()
        self.assertEqual(row["status"], "ACTIVE")
        self.assertIn("Premium Owner", row["billing_json"])
        self.assertEqual(checkout["status"], "PAID")
        self.assertIn("Strada Test 1", checkout["billing_json"])

    def test_annual_pay_in_advance_refunds_unused_prepaid_period(self):
        now = int(time.time())
        sid = "UMN-PREMIUM-" + "E" * 20
        with self.app.app_context():
            conn = MODULE.db()
            conn.execute(
                """INSERT INTO subscriptions(subscription_id,owner,plan,card_id,status,amount_minor,started_at,
                period_start,period_end,next_charge_at,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (sid, self.owner, "annual", self.card_id, "ACTIVE", 69110, now - 300 * 86400,
                 now - 300 * 86400, now + 65 * 86400, now + 65 * 86400, now - 300 * 86400, now),
            )
            conn.commit()
            conn.close()
        calls = []
        def finance(method, owner, payload=None, action=""):
            calls.append((method, owner, payload, action))
            return {"ok": True, "credited": True, "balance_minor": 100000}, 201
        with patch.object(MODULE, "admin_finance_call", side_effect=finance):
            advance = self.client.post(
                "/api/subscriptions/pay-in-advance", json={},
                headers={"X-CSRF-Token": "premium-csrf"},
                base_url="https://shop.umn.internal",
            )
            self.assertEqual(advance.status_code, 200, advance.get_json())
            self.assertEqual(advance.get_json()["paid_minor"], 86388)
            cancel = self.client.post(
                "/api/subscriptions/cancel", json={},
                headers={"X-CSRF-Token": "premium-csrf"},
                base_url="https://shop.umn.internal",
            )
        self.assertEqual(cancel.status_code, 200, cancel.get_json())
        self.assertEqual(calls[0][2]["amount_minor"], 86388)
        self.assertEqual(calls[1][3], "/subscription/sync-website")
        self.assertEqual(calls[2][3], "/credit")
        self.assertGreater(cancel.get_json()["virtual_refund_minor"], 86388)

    def test_annual_subscription_rolls_unused_allowance_monthly(self):
        now = int(time.time())
        sid = "UMN-PREMIUM-" + "D" * 20
        with self.app.app_context():
            conn = MODULE.db()
            conn.execute(
                """INSERT INTO subscriptions(subscription_id,owner,plan,card_id,status,amount_minor,started_at,
                period_start,period_end,next_charge_at,carry_tokens,carry_messages,carry_processing,
                allowance_tokens,allowance_messages,allowance_processing,used_tokens,used_messages,used_processing,
                quota_reset_at,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (sid, self.owner, "annual", self.card_id, "ACTIVE", 69110, now - 60 * 86400,
                 now - 30 * 86400, now + 305 * 86400, now + 305 * 86400, 50, 2, 4,
                 1000000, 10000, 600000, 250, 5, 10, now - 1, now - 60 * 86400, now),
            )
            conn.commit()
            conn.close()
        with self.app.app_context(), patch.object(
            MODULE, "admin_finance_call", return_value=({"ok": True, "website_hosting_full": True}, 200)
        ) as sync_call:
            self.assertTrue(MODULE._roll_premium_quota_once())
            self.assertEqual(sync_call.call_args.args[3], "/subscription/sync-website")
            self.assertIn("subscription", sync_call.call_args.args[2])
        with self.app.app_context():
            conn = MODULE.db()
            row = conn.execute("SELECT * FROM subscriptions WHERE subscription_id=?", (sid,)).fetchone()
            conn.close()
        self.assertEqual(row["carry_tokens"], 999800)
        self.assertEqual(row["carry_messages"], 9997)
        self.assertEqual(row["carry_processing"], 599994)
        self.assertEqual(row["used_tokens"], 0)
        self.assertEqual(row["used_messages"], 0)
        self.assertEqual(row["used_processing"], 0)
        self.assertGreater(row["quota_reset_at"], now)

if __name__ == "__main__":
    unittest.main()
