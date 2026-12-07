import importlib.util, os, tempfile, unittest
TMP=tempfile.TemporaryDirectory()
os.environ["UMN_WEBSITE_DATA"]=TMP.name
os.environ["UMN_WEBSITE_CONTROL_SECRET"]="test-control-secret"
os.environ["UMN_WEBSITE_LICENSE_SECRET"]="test-license-secret"
spec=importlib.util.spec_from_file_location("umn_website_engine",os.path.join(os.path.dirname(__file__),"..","engine.py"))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class Tests(unittest.TestCase):
 def test_catalogue_counts(self):
  self.assertEqual(len(m.SIMPLE_FEATURES),25);self.assertEqual(len(m.ADVANCED_FEATURES),25)
 def test_reserved_names(self):
  for name in ("admin","api","auth","mail","dns","dashboard"):
   with self.assertRaises(Exception):m.normalize_label(name)
 def test_valid_label(self):self.assertEqual(m.normalize_label("my-site-2"),"my-site-2")
 def test_scripts_and_events_removed(self):
  x=m.sanitize('<h1 onclick="alert(1)">Hello</h1><script>alert(2)</script><p>Safe</p>')
  self.assertIn("<h1>Hello</h1>",x);self.assertNotIn("onclick",x);self.assertNotIn("alert",x)
 def test_http_external_link_removed(self):
  x=m.sanitize('<a href="http://bad.example">bad</a><a href="https://good.example">good</a>')
  self.assertNotIn("http://",x);self.assertIn("https://good.example",x)
if __name__=="__main__":unittest.main()
