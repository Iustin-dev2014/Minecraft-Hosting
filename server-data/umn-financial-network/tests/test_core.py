import os, tempfile, unittest
from pathlib import Path
os.environ["UMN_FINANCE_API_KEY"]="test"
tmp=tempfile.TemporaryDirectory(); os.environ["UMN_FINANCE_DB"]=str(Path(tmp.name)/"test.sqlite3")
import app
class CoreTests(unittest.TestCase):
    def setUp(self): app.init()
    def test_account_transfer_and_balance(self):
        import sqlite3
        with app.connect() as d:
            a="a"; b="b"
            d.execute("INSERT OR IGNORE INTO accounts(id,owner) VALUES('a','Alice'),('b','Bob')")
            d.execute("INSERT INTO ledger(txid,account_id,amount_minor,kind) VALUES('seed','a',5000,'opening')")
            app.post(d,"transfer",1250,a,b)
            self.assertEqual(app.balance(d,a),3750)
            self.assertEqual(app.balance(d,b),1250)
    def test_insufficient_funds_rolls_back(self):
        with app.connect() as d:
            d.execute("INSERT OR IGNORE INTO accounts(id,owner) VALUES('c','Carol'),('d','Dan')")
            with self.assertRaises(ValueError): app.post(d,"transfer",100,"c","d")
            self.assertEqual(app.balance(d,"c"),0)
    def test_iso8583(self):
        msg=app.iso8583_pack("0200",{"3":"000000","4":"000000001000","11":"123456","49":"RON"})
        self.assertTrue(msg.startswith("0200"))
    def test_pain001(self):
        xml=app.pain001({"debtor":"A","creditor":"B","amount_minor":1000})
        self.assertIn("pain.001.001.03",xml); self.assertIn("10.00",xml)
if __name__=="__main__": unittest.main()
