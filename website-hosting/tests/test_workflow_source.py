import re
import textwrap
import unittest
from pathlib import Path


class HostingWorkflowSourceTests(unittest.TestCase):
    def test_owner_server_controls_are_independent_of_website_entitlements(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        for route in ("start", "stop", "restart"):
            marker = f"@app.post('/api/{route}')"
            self.assertIn(marker, workflow)
            route_source = workflow.split(marker, 1)[1].split("@app.", 1)[0]
            self.assertIn("@roles('Owner', 'Admin')", route_source)
            self.assertNotIn("require_owner_feature", route_source)

    def test_modrinth_version_dependencies_are_exposed_and_rendered(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        self.assertIn("'dependencies':version.get('dependencies',[]) or []", workflow)
        self.assertIn("No required dependencies", workflow)
        self.assertIn("Required dependencies:", workflow)

    def test_certificate_san_validation_allows_only_explicit_finance_service_hosts(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        self.assertIn('finance_service_names = {"shop.umn.internal", "checkout.api.umn.internal"}', workflow)
        self.assertIn("normalized not in finance_service_names and not is_single_label_site", workflow)
        self.assertIn("Admin returned an invalid published website or approved Finance hostname.", workflow)

    def test_finance_password_reauth_allows_exact_private_dashboard_origin(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        admin = (root / "server" / "umn_api.py").read_text(encoding="utf-8") if (root / "server" / "umn_api.py").exists() else ""
        self.assertIn("request.headers.get('Origin')", workflow)
        self.assertNotIn("request.host_url", workflow)
        self.assertIn("dashboard[.]umn[.]internal", workflow)
        self.assertIn("checkout[.]api[.]umn[.]internal", workflow)
        self.assertIn("(?::(?:443|8443))?", workflow)
        self.assertIn("Finance reauthentication is not available on this host.", workflow)
        self.assertIn("finance_owner_identity = str(os.environ.get('UMN_ACCOUNT_LOGIN') or '').strip()", workflow)
        self.assertIn("'username': finance_owner_identity, 'parent_origin': parent_origin", workflow)
        self.assertIn("Identitatea GitHub Owner înregistrată pentru această instanță nu este disponibilă în Hosting.", workflow)

    def test_finance_reauth_origin_pattern_accepts_dashboard_and_checkout_only(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        pattern_line = next((line for line in workflow.splitlines() if "r'https://(?:checkout[.]" in line), None)
        self.assertIsNotNone(pattern_line, "Finance reauthentication origin allowlist is missing.")
        pattern = pattern_line.split("r'", 1)[1].rsplit("'", 1)[0]
        for origin in (
            "https://checkout.api.umn.internal",
            "https://checkout.api.umn.internal:8443",
            "https://api.umn.internal:8443",
            "https://shop.umn.internal:8443",
            "https://dashboard.umn.internal:8443",
            "https://node.dashboard.umn.internal:8443",
        ):
            self.assertIsNotNone(re.fullmatch(pattern, origin), origin)
        for origin in (
            "https://evil.umn.internal",
            "http://dashboard.umn.internal",
            "https://node.dashboard.umn.internal:9443",
        ):
            self.assertIsNone(re.fullmatch(pattern, origin), origin)

    def test_ai_credit_auth_popup_preserves_diagnostics_and_never_silently_closes(self):
        root = Path(__file__).resolve().parents[2]
        finance = (root / "website-hosting" / "umn_financial.py").read_text(encoding="utf-8")
        start = finance.index('AI_CREDIT_CHECKOUT=r"""')
        end = finance.index('AI_CREDIT_PROCESSING=r"""', start)
        checkout = finance[start:end]
        self.assertIn("popupNotice(popup,'Nu s-a putut pregăti UMN Auth'", checkout)
        self.assertIn("credentials:'same-origin'", checkout)
        self.assertIn("identitatea Owner înregistrată", checkout)
        self.assertIn("popup.location.href=u.href", checkout)
        self.assertIn("HTTP '+r.status", checkout)
        self.assertNotIn("if(!popup.closed)popup.close()", checkout)
        self.assertNotIn("prompt(", checkout)

    def test_private_certificate_api_retries_during_coordinated_runner_restarts(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        self.assertIn("def admin_request(method, url, **kwargs):", workflow)
        self.assertIn("for attempt in range(1, 13):", workflow)
        self.assertIn("requests.request(method, url, **kwargs)", workflow)
        self.assertIn("Admin API remained unavailable after 12 attempts", workflow)

    def test_complete_hosting_regression_suite_runs_after_infrastructure_startup(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        names = [line.strip().split("- name:", 1)[1].strip() for line in workflow.splitlines() if "- name:" in line]
        self.assertLess(names.index("Start dashboard"), names.index("Prepare hosting session without starting Minecraft"))
        self.assertLess(names.index("Prepare hosting session without starting Minecraft"), names.index("Run complete Minecraft Hosting regression suite after all services are ready"))
        self.assertLess(names.index("Start UMN live log relay after hosting infrastructure is ready"), names.index("Run complete Minecraft Hosting regression suite after all services are ready"))
        self.assertLess(names.index("Run complete Minecraft Hosting regression suite after all services are ready"), names.index("Hosting session"))

    def test_minecraft_worlds_use_a_prepared_isolated_container_pool(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        dockerfile = (root / "minecraft-runtime" / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("Prewarm isolated Minecraft world container pool before runner registration", workflow)
        self.assertIn("UMN_MINECRAFT_CONTAINER_POOL=umn-minecraft-world-pool-0,umn-minecraft-world-pool-1", workflow)
        self.assertIn("docker create --name", workflow)
        self.assertIn("--memory 12g", workflow)
        self.assertIn("target=/data", workflow)
        self.assertIn("def select_world_container():", workflow)
        self.assertIn("docker exec", workflow)
        self.assertIn("['docker', 'top'", workflow)
        self.assertNotIn("process = subprocess.Popen(args, cwd=ROOT", workflow)
        self.assertIn("FROM eclipse-temurin:", dockerfile)
        self.assertIn('CMD ["tail", "-f", "/dev/null"]', dockerfile)

    def test_minecraft_pool_cleanup_never_removes_persistent_world_files(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        cleanup = workflow.split("name: Stop hosting services", 1)[1].split("name: Sync or purge private Owner credentials", 1)[0]
        self.assertIn("docker rm -f \"$name\"", cleanup)
        self.assertIn("persistent server-data remains", cleanup)
        self.assertNotIn("docker rm -v", cleanup)
        self.assertNotIn("rm -rf server-data", cleanup)

    def test_generated_flask_application_python_compiles(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        match = re.search(r"(?ms)^[ \t]*cat > app\.py <<'PY'[ \t]*\n(.*?)^[ \t]*PY[ \t]*$", workflow)
        self.assertIsNotNone(match, "Could not locate the generated Hosting Flask application.")
        source = textwrap.dedent(match.group(1))
        compile(source, "generated_app.py", "exec")


    def test_finance_startup_check_uses_values_exported_through_github_env(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        start = workflow.index("UMN - Verify persistent Admin Finance card key and migrate legacy envelope")
        end = workflow.index("    - name:", start + 10)
        step = workflow[start:end]
        restore = workflow.index("Restore Owner credentials from private Admin")
        publish = workflow.index("Publish private Tailscale Minecraft endpoint")
        self.assertLess(restore, start)
        self.assertLess(start, publish)
        self.assertIn('os.environ.get("UMN_ADMIN_TAILSCALE_IP", "")', step)
        self.assertNotIn("UMN_ADMIN_TAILSCALE_IP: ${{ env.UMN_ADMIN_TAILSCALE_IP }}", step)

    def test_shop_and_checkout_have_private_dns_tls_and_route_smoke_checks(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        start = workflow.index("Verify UMN Shop and Checkout DNS, TLS and route isolation")
        end = workflow.index("Prepare hosting session without starting Minecraft", start)
        step = workflow[start:end]
        for host in ("shop.umn.internal", "checkout.api.umn.internal"):
            self.assertIn(host, step)
        self.assertIn('dig +time=3 +tries=1 +short @"$ADMIN_IP" "$host" A', step)
        self.assertIn('sleep 5', step)
        self.assertNotIn('getent ahostsv4 "$host"', step)
        self.assertIn('--cacert runtime/umn-root-ca.crt', step)
        self.assertIn('if [ "$SHOP_CODE" != "200" ]', step)
        self.assertIn('if [ "$CHECKOUT_CODE" != "401" ]', step)
        self.assertIn("route isolation passed", step)

    def test_hosting_startup_checks_and_migrates_admin_finance_key_before_dashboard(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        self.assertIn("Verify persistent Admin Finance card key and migrate legacy envelope", workflow)
        self.assertIn("/api/v1/finance/{instance}/card-key", workflow)
        self.assertIn("legacy records are migrated without rotating the card key", workflow)

    def test_bank_shop_and_checkout_require_verified_owner_session_after_handoff(self):
        root = Path(__file__).resolve().parents[2]
        finance = (root / "website-hosting" / "umn_financial.py").read_text(encoding="utf-8")
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        self.assertLess(finance.index("def financial_domain_session_router"), finance.index("def finance_owner_session_guard"))
        self.assertIn("UMN_FINANCE_OWNER_SESSION_VALID", finance)
        self.assertIn("app.config['UMN_FINANCE_OWNER_SESSION_VALID'] = owner_finance_session_valid", workflow)
        self.assertIn("if user.get('role') == 'Owner':", workflow)
        self.assertIn("umn_finance_owner_handoff_verified", workflow)
        self.assertIn("handoff_expires >= int(time.time())", workflow)
        self.assertIn('if request.method=="GET" and path=="/shop":return None', finance)
        self.assertIn('path=="/shop/open"', finance)
        self.assertIn('path=="/api/shop/orders"', finance)
        self.assertIn('re.fullmatch(r"/checkout/payment/session/[A-Za-z0-9_-]{32,64}",path)', finance)
        self.assertIn("if current_app.testing and not callable(validator):", finance)

    def test_shop_is_tokenless_and_cross_owner_cards_require_explicit_sharing(self):
        root = Path(__file__).resolve().parents[2]
        finance = (root / "website-hosting" / "umn_financial.py").read_text(encoding="utf-8")
        self.assertIn('return redirect("https://shop.umn.internal/shop",code=302)', finance)
        self.assertIn('checkout_path="https://checkout.api.umn.internal/checkout/payment/session/"+token+"?handoff="+handoff', finance)
        self.assertIn('issue_domain_handoff(u,"checkout.api.umn.internal")', finance)
        self.assertIn("window.open('about:blank','_blank')", finance)
        self.assertIn("checkoutTab.location.replace(d.checkout_path)", finance)
        self.assertNotIn("location.href=d.checkout_path", finance)
        self.assertIn("def card_share_authorized(c,card,spender):", finance)
        self.assertIn("async function unshareCard(id,username)", finance)
        self.assertIn("enabled:false", finance)
        self.assertIn("CREATE TABLE IF NOT EXISTS card_shares", finance)
        self.assertIn('@bp.post("/api/bank/cards/<cid>/share")', finance)
        self.assertIn('card_owner=str(card["owner"])', finance)

    def test_finance_reauth_resolves_signed_handoff_alias_to_the_unique_owner(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        self.assertIn("def finance_session_owner_username(username=None):", workflow)
        self.assertIn("finance_username = finance_session_owner_username(username)", workflow)
        self.assertIn("finance_session_owner_username(session.get('username')) != username", workflow)
        self.assertIn("owner_accounts = [name for name, user in users.items()", workflow)
        login_start = workflow.index("@app.post('/api/login')")
        login_end = workflow.index("@app.post('/api/login/2fa/complete')", login_start)
        owner_login = workflow[login_start:login_end]
        self.assertIn("request.headers.get('Origin')", owner_login)
        self.assertIn("'parent_origin': parent_origin", owner_login)
    def test_public_shop_has_native_login_and_allows_login_api_before_session(self):
        root = Path(__file__).resolve().parents[2]
        finance = (root / "website-hosting" / "umn_financial.py").read_text(encoding="utf-8")
        self.assertIn('request.path in {"/api/login","/api/login/2fa/complete"}', finance)
        self.assertIn("function shopLogin()", finance)
        self.assertIn('id="shopLoginUsername"', finance)
        self.assertIn("window.addEventListener('message',onMessage)", finance)
    def test_finance_key_errors_preserve_admin_diagnostic_reason(self):
        root = Path(__file__).resolve().parents[2]
        source = (root / "website-hosting" / "umn_financial.py").read_text(encoding="utf-8")
        self.assertIn("persistent_encryption_root_unavailable", source)
        self.assertIn("stored_finance_card_key_unreadable_or_persistence_failed", source)
        self.assertIn("Admin a respins identitatea runnerului UMN", source)
        self.assertNotIn('raise RuntimeError("Cheia persistentă de criptare UMN nu este disponibilă în Admin.")', source)


if __name__ == "__main__":
    unittest.main()
