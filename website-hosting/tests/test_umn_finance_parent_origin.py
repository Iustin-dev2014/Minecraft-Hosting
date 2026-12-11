import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKFLOW = (ROOT / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")


class UMNFinancePopupOriginTests(unittest.TestCase):
    def test_finance_reauth_validates_the_real_opener_origin_before_creating_challenge(self):
        block = WORKFLOW.split("@app.post('/api/finance/reauth/start')", 1)[1].split(
            "@app.post('/api/finance/reauth/complete')", 1
        )[0]
        self.assertIn("parent_origin = str(request.headers.get('Origin') or '').strip().rstrip('/').lower()", block)
        self.assertNotIn("request.host_url", block)
        self.assertIn("request.headers.get('Origin')", block)
        self.assertIn("if not allowed_parent_origin:", block)
        self.assertIn("'parent_origin': parent_origin", block)
        self.assertLess(block.index("if not allowed_parent_origin:"), block.index("admin_owner_2fa_call('POST', 'login'"))

    def test_finance_reauth_uses_browser_origin_not_wsgi_internal_scheme(self):
        block = WORKFLOW.split("@app.post('/api/finance/reauth/start')", 1)[1].split(
            "@app.post('/api/finance/reauth/complete')", 1
        )[0]
        self.assertIn("request.headers.get('Origin')", block)
        self.assertIn("parent_origin = str(request.headers.get('Origin')", block)
        self.assertIn("if not allowed_parent_origin:", block)
        self.assertNotIn("request.host_url", block)

    def test_checkout_and_bank_popup_origins_are_in_the_allowlist(self):
        self.assertIn("checkout[.]api[.]umn[.]internal", WORKFLOW)
        self.assertIn("shop[.]umn[.]internal", WORKFLOW)
        self.assertIn("[.]dashboard[.]umn[.]internal", WORKFLOW)


    def test_finance_reauth_defines_canonical_owner_identity_before_password_challenge(self):
        block = WORKFLOW.split("@app.post('/api/finance/reauth/start')", 1)[1].split(
            "@app.post('/api/finance/reauth/complete')", 1
        )[0]
        self.assertIn("finance_owner_identity = str(os.environ.get('UMN_ACCOUNT_LOGIN') or '').strip()", block)
        self.assertLess(block.index("finance_owner_identity ="), block.index("admin_owner_2fa_call('POST', 'finance-password'"))
        self.assertIn("/account/password/login/", WORKFLOW)
        self.assertNotIn("/account/finance/password/", WORKFLOW)



if __name__ == "__main__":
    unittest.main()
