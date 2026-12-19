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

    def test_delete_route_is_disabled_by_persistent_data_protection(self):
        self.assertIn("Persistent-data protection is enabled: installed Minecraft files cannot be deleted", self.source)
        self.assertIn("), 403)", self.source)
        self.assertNotIn("target.unlink()", self.source)

    def test_persistent_user_records_and_backup_data_cannot_be_deleted_or_replaced(self):
        self.assertIn("Persistent-data protection is enabled: Hosting user records cannot be deleted", self.source)
        self.assertNotIn("users_data.pop(username, None)", self.source)
        self.assertIn("backup restore cannot replace or delete current server files", self.source)
        self.assertIn("Permanent server purge is disabled", self.source)

    def test_dashboard_exposes_upload_controls_without_file_deletion(self):
        self.assertIn('id="pluginFile"', self.source)
        self.assertIn('id="modFile"', self.source)
        self.assertIn("uploadAddon('plugins')", self.source)
        self.assertIn("uploadAddon('mods')", self.source)
        self.assertNotIn("remove.onclick=()=>deleteAddon", self.source)
        self.assertIn("Persistent-data protection is enabled: Minecraft files cannot be deleted", self.source)


if __name__ == "__main__":
    unittest.main()
