import re
import textwrap
import unittest
from pathlib import Path


class HostingWorkflowSourceTests(unittest.TestCase):
    def test_owner_server_controls_are_independent_of_website_entitlements(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        for route, feature in (("start", "visitor_start"), ("stop", "visitor_stop"), ("restart", "visitor_restart")):
            pattern = rf"(?s)@app\.post\('/api/{route}'\).*?require_owner_feature\('{feature}'\)"
            self.assertRegex(workflow, pattern)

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

    def test_generated_flask_application_python_compiles(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        match = re.search(r"(?ms)^[ \t]*cat > app\.py <<'PY'[ \t]*\n(.*?)^[ \t]*PY[ \t]*$", workflow)
        self.assertIsNotNone(match, "Could not locate the generated Hosting Flask application.")
        source = textwrap.dedent(match.group(1))
        compile(source, "generated_app.py", "exec")


if __name__ == "__main__":
    unittest.main()
