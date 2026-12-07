import re
import textwrap
import unittest
from pathlib import Path


class HostingWorkflowSourceTests(unittest.TestCase):
    def test_minecraft_server_controls_require_website_entitlements(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        for route, feature in (("start", "visitor_start"), ("stop", "visitor_stop"), ("restart", "visitor_restart")):
            pattern = rf"@app\\.post\\('/api/{route}'\\).*?require_owner_feature\\('{feature}'\\)"
            self.assertRegex(workflow, pattern)

    def test_generated_flask_application_python_compiles(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
        match = re.search(r"(?ms)^[ \t]*cat > app\.py <<'PY'[ \t]*\n(.*?)^[ \t]*PY[ \t]*$", workflow)
        self.assertIsNotNone(match, "Could not locate the generated Hosting Flask application.")
        source = textwrap.dedent(match.group(1))
        compile(source, "generated_app.py", "exec")


if __name__ == "__main__":
    unittest.main()
