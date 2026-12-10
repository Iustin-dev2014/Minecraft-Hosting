import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "hosting-V1.19-umn.yml"


class AddonWorkflowContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = WORKFLOW.read_text(encoding="utf-8")

    def test_upload_and_delete_routes_are_in_runtime_workflow(self):
        self.assertIn("@app.delete('/api/addons/<kind>/<filename>')", self.source)
        self.assertIn("@app.post('/api/addons/upload')", self.source)
        self.assertIn("@roles('Owner', 'Admin')", self.source)
        self.assertIn("100 * 1024 * 1024", self.source)
        self.assertIn("Only JAR files are accepted", self.source)

    def test_delete_route_rejects_traversal_and_symlinks(self):
        self.assertIn("Path(filename).name != filename", self.source)
        self.assertIn("raw_target.is_symlink()", self.source)
        self.assertIn("target.parent != folder", self.source)

    def test_dashboard_exposes_mobile_upload_and_delete_controls(self):
        self.assertIn("id=\\'pluginFile\\'", self.source)
        self.assertIn("id=\\'modFile\\'", self.source)
        self.assertIn("uploadAddon(\\'plugins\\')", self.source)
        self.assertIn("uploadAddon(\\'mods\\')", self.source)
        self.assertIn("async function deleteAddon", self.source)
        self.assertIn("encodeURIComponent(filename)", self.source)


if __name__ == "__main__":
    unittest.main()
