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

    def test_addon_deletion_is_manual_role_gated_and_path_safe(self):
        block = self.source.split("@app.delete('/api/addons/<kind>/<filename>')", 1)[1].split(
            "@app.post('/api/addons/upload')", 1
        )[0]
        self.assertIn("@roles('Owner', 'Admin')", block)
        self.assertIn("Path(filename).name != filename", block)
        self.assertIn("target.unlink()", block)
        self.assertIn("if(!filename||!confirm(", self.source)
        self.assertIn("remove.onclick=()=>deleteAddon(kind,item.name)", self.source)

    def test_manual_account_delete_backup_restore_and_full_purge_controls(self):
        user_delete = self.source.split("@app.delete('/api/users/<username>')", 1)[1].split(
            "@app.post('/api/shutdown')", 1
        )[0]
        self.assertIn("@roles('Owner')", user_delete)
        self.assertIn("users_data.pop(username, None)", user_delete)
        self.assertIn("username == current", user_delete)
        self.assertIn("async function deleteUser(username)", self.source)
        self.assertIn("remove.onclick=()=>deleteUser(item.username)", self.source)
        restore = self.source.split("@app.post('/api/backups/restore')", 1)[1].split(
            "@app.get('/api/users')", 1
        )[0]
        self.assertIn("@roles('Owner')", restore)
        self.assertIn("if running():", restore)
        self.assertIn("data.get('confirmation') != 'RESTORE BACKUP'", restore)
        self.assertIn("shutil.rmtree(ROOT)", restore)
        purge = self.source.split("@app.post('/api/purge')", 1)[1].split("PAGE =", 1)[0]
        self.assertIn("@roles('Owner')", purge)
        self.assertIn("data.get('confirmation') != 'PURGE SERVER'", purge)
        emergency = self.source.split("@app.post('/api/emergency')", 1)[1].split("@app.post('/api/purge')", 1)[0]
        self.assertIn("@roles('Owner')", emergency)
        self.assertIn("RUNTIME.joinpath('purge.flag')", purge)
        full_purge = self.source.split("name: FULL SERVER PURGE", 1)[1].split(
            "name: Persist server data", 1
        )[0]
        self.assertIn("if [ ! -f runtime/purge.flag ]; then", full_purge)
        self.assertIn("touch \"$RUNNER_TEMP/minecraft-hosting-full-purge\"", full_purge)
        self.assertIn("shutil.rmtree(item)", full_purge)
        self.assertIn("Full purge performed; skipping normal persistence.", self.source)
        self.assertIn("Force kill the server. World saving is NOT guaranteed.", self.source)

    def test_dashboard_exposes_upload_and_manual_delete_controls(self):
        self.assertIn('id="pluginFile"', self.source)
        self.assertIn('id="modFile"', self.source)
        self.assertIn("uploadAddon('plugins')", self.source)
        self.assertIn("uploadAddon('mods')", self.source)
        self.assertIn("remove.onclick=()=>deleteAddon(kind,item.name)", self.source)
        self.assertIn("async function deleteAddon(kind,filename)", self.source)


if __name__ == "__main__":
    unittest.main()
