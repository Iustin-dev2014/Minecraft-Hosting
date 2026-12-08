#!/usr/bin/env python3
"""UMN synthetic financial sandbox. Standard-library only; never use real payment data."""
import json, os, sqlite3, uuid, hmac
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from xml.etree.ElementTree import Element, SubElement, tostring

DB = os.environ.get("UMN_FINANCE_DB", str(Path(__file__).with_name("umn-finance.sqlite3")))
API_KEY = os.environ.get("UMN_FINANCE_API_KEY", "")
HOST = os.environ.get("UMN_FINANCE_HOST", "127.0.0.1")
PORT = int(os.environ.get("UMN_FINANCE_PORT", "8787"))

def connect():
    db = sqlite3.connect(DB, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    return db

def init():
    with connect() as d:
        d.executescript("""
        CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY, owner TEXT NOT NULL, currency TEXT NOT NULL DEFAULT 'RON', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY AUTOINCREMENT, txid TEXT NOT NULL, account_id TEXT NOT NULL REFERENCES accounts(id), amount_minor INTEGER NOT NULL, kind TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE INDEX IF NOT EXISTS ledger_account_idx ON ledger(account_id,id);
        CREATE TABLE IF NOT EXISTS transactions(id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, amount_minor INTEGER NOT NULL, from_account TEXT, to_account TEXT, merchant_id TEXT, reference TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS merchants(id TEXT PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS cards(id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id), label TEXT NOT NULL, token TEXT NOT NULL UNIQUE, status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS products(id TEXT PRIMARY KEY, name TEXT NOT NULL, price_minor INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id), product_id TEXT NOT NULL REFERENCES products(id), product_name TEXT NOT NULL, quantity INTEGER NOT NULL, amount_minor INTEGER NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS subscriptions(account_id TEXT PRIMARY KEY REFERENCES accounts(id), status TEXT NOT NULL, monthly_fee_minor INTEGER NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        """)

def balance(d, aid):
    row=d.execute("SELECT COALESCE(SUM(amount_minor),0) n FROM ledger WHERE account_id=?",(aid,)).fetchone()
    return int(row["n"])

def account(d, aid):
    row=d.execute("SELECT * FROM accounts WHERE id=?",(aid,)).fetchone()
    if not row: raise ValueError("account_not_found")
    return row

def ensure_system_account(d, aid, label):
    d.execute("INSERT OR IGNORE INTO accounts(id,owner) VALUES(?,?)",(aid,label))
    return aid

def post(d, kind, amount, src=None, dst=None, merchant=None, ref=None):
    if not isinstance(amount,int) or isinstance(amount,bool) or amount<=0 or amount>100_000_000:
        raise ValueError("invalid_amount_minor")
    if src: account(d,src)
    if dst: account(d,dst)
    if src and balance(d,src)<amount: raise ValueError("insufficient_funds")
    txid=str(uuid.uuid4())
    d.execute("INSERT INTO transactions(id,kind,status,amount_minor,from_account,to_account,merchant_id,reference) VALUES(?,?,?,?,?,?,?,?)",
              (txid,kind,"approved",amount,src,dst,merchant,ref))
    if src:
        d.execute("INSERT INTO ledger(txid,account_id,amount_minor,kind) VALUES(?,?,?,?)",(txid,src,-amount,kind))
    if dst:
        d.execute("INSERT INTO ledger(txid,account_id,amount_minor,kind) VALUES(?,?,?,?)",(txid,dst,amount,kind))
    # Synthetic clearing legs keep each external transaction double-entry balanced.
    if src and not dst:
        clearing=ensure_system_account(d,"_UMN_CLEARING_"+kind.upper(),"UMN simulated "+kind+" clearing")
        d.execute("INSERT INTO ledger(txid,account_id,amount_minor,kind) VALUES(?,?,?,?)",(txid,clearing,amount,kind+"_clearing"))
    elif dst and not src:
        clearing=ensure_system_account(d,"_UMN_CLEARING_"+kind.upper(),"UMN simulated "+kind+" clearing")
        d.execute("INSERT INTO ledger(txid,account_id,amount_minor,kind) VALUES(?,?,?,?)",(txid,clearing,-amount,kind+"_clearing"))
    return txid

# Small educational ISO 8583 ASCII packager: MTI + field bitmap + field data.
# Supported fields: 2 LLVAR, 3/4/7/11/37/41/42/49 fixed length. Not a network profile.
FIXED={3:6,4:12,7:10,11:6,37:12,41:8,42:15,49:3}
def iso8583_pack(mti, fields):
    if not isinstance(mti,str) or len(mti)!=4 or not mti.isdigit(): raise ValueError("invalid_mti")
    values={int(k):str(v) for k,v in fields.items()}
    if any(k not in FIXED and k!=2 for k in values): raise ValueError("unsupported_field")
    bits=[0]*64
    for k in values:
        if not 2<=k<=64: raise ValueError("invalid_field")
        bits[k-1]=1
    bitmap=bytearray(8)
    for i,b in enumerate(bits):
        if b: bitmap[i//8]|=1<<(7-i%8)
    body=""
    for k in sorted(values):
        v=values[k]
        if k==2:
            if len(v)>19 or not v.isdigit(): raise ValueError("invalid_field_2")
            body+=f"{len(v):02d}"+v
        else:
            if len(v)!=FIXED[k]: raise ValueError(f"field_{k}_must_be_{FIXED[k]}_chars")
            body+=v
    return (mti+bitmap.hex().upper()+body)

def pain001(data):
    amt=data.get("amount_minor")
    if not isinstance(amt,int) or amt<=0: raise ValueError("invalid_amount_minor")
    root=Element("Document",{"xmlns":"urn:iso:std:iso:20022:tech:xsd:pain.001.001.03"})
    init=SubElement(root,"CstmrCdtTrfInitn"); grp=SubElement(init,"GrpHdr")
    SubElement(grp,"MsgId").text=str(uuid.uuid4())
    SubElement(grp,"CreDtTm").text="2026-12-08T00:00:00"
    SubElement(grp,"NbOfTxs").text="1"
    SubElement(grp,"CtrlSum").text=f"{Decimal(amt)/100:.2f}"
    pmt=SubElement(init,"PmtInf"); SubElement(pmt,"PmtInfId").text="UMN-SIM"
    SubElement(pmt,"PmtMtd").text="TRF"
    tx=SubElement(pmt,"CdtTrfTxInf"); amt_el=SubElement(tx,"Amt")
    SubElement(amt_el,"InstdAmt",{"Ccy":"RON"}).text=f"{Decimal(amt)/100:.2f}"
    SubElement(tx,"Dbtr").text=str(data.get("debtor","UMN SIM DEBTOR"))
    SubElement(tx,"Cdtr").text=str(data.get("creditor","UMN SIM CREDITOR"))
    SubElement(tx,"RmtInf").text=str(data.get("reference","UMN sandbox transfer"))
    return tostring(root,encoding="unicode")

class Handler(BaseHTTPRequestHandler):
    server_version="UMNFinanceSim/0.1"
    def send(self,status,obj,ctype="application/json"):
        raw=obj.encode() if isinstance(obj,str) else json.dumps(obj).encode()
        self.send_response(status); self.send_header("Content-Type",ctype+"; charset=utf-8")
        self.send_header("Content-Length",str(len(raw))); self.send_header("X-Content-Type-Options","nosniff")
        self.end_headers(); self.wfile.write(raw)
    def body(self):
        n=int(self.headers.get("Content-Length","0"))
        if n>65536: raise ValueError("request_too_large")
        return json.loads(self.rfile.read(n) or b"{}")
    def authorized(self):
        got=self.headers.get("Authorization","")
        return bool(API_KEY) and hmac.compare_digest(got,"Bearer "+API_KEY)
    def do_GET(self):
        path=urlparse(self.path).path
        if path=="/health": return self.send(200,{"ok":True,"service":"umn-financial-network","mode":"simulation"})
        if path=="/":
            try: return self.send(200,Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8"),"text/html")
            except OSError: return self.send(503,{"error":"dashboard_unavailable"})
        if not self.authorized(): return self.send(401,{"error":"unauthorized"})
        bits=path.strip("/").split("/")
        try:
            with connect() as d:
                if path=="/v1/dashboard":
                    accounts=[{"id":x["id"],"owner":x["owner"],"balance":balance(d,x["id"])} for x in d.execute("SELECT * FROM accounts WHERE id NOT LIKE '_UMN_CLEARING_%'").fetchall()]
                    cards=[dict(x) for x in d.execute("SELECT id,account_id,label,token,status FROM cards").fetchall()]
                    products=[{"id":x["id"],"name":x["name"],"price":x["price_minor"]} for x in d.execute("SELECT * FROM products WHERE active=1").fetchall()]
                    orders=[{"id":x["id"],"product_name":x["product_name"],"amount":x["amount_minor"],"status":x["status"]} for x in d.execute("SELECT * FROM orders ORDER BY created_at DESC LIMIT 100").fetchall()]
                    subs=[dict(x) for x in d.execute("SELECT account_id,status,monthly_fee_minor AS monthly_fee,updated_at FROM subscriptions").fetchall()]
                    tx=[dict(x) for x in d.execute("SELECT * FROM transactions ORDER BY created_at DESC LIMIT 100").fetchall()]
                    return self.send(200,{"accounts":accounts,"cards":cards,"products":products,"orders":orders,"subscriptions":subs,"transactions":tx})
                if len(bits)==3 and bits[:2]==["v1","wallet"]:
                    a=account(d,bits[2]); rows=d.execute("SELECT id,kind,status,amount_minor,from_account,to_account,created_at FROM transactions WHERE from_account=? OR to_account=? ORDER BY created_at DESC LIMIT 30",(bits[2],bits[2])).fetchall()
                    return self.send(200,{"account_id":a["id"],"owner":a["owner"],"balance_minor":balance(d,a["id"]),"currency":"RON","transactions":[dict(x) for x in rows]})
                if len(bits)==3 and bits[:2]==["v1","accounts"]:
                    a=account(d,bits[2]); return self.send(200,{"id":a["id"],"owner":a["owner"],"currency":a["currency"],"balance_minor":balance(d,a["id"])})
                if len(bits)==3 and bits[:2]==["v1","transactions"]:
                    rows=d.execute("SELECT * FROM transactions WHERE from_account=? OR to_account=? ORDER BY created_at DESC LIMIT 100",(bits[2],bits[2])).fetchall()
                    return self.send(200,[dict(x) for x in rows])
            return self.send(404,{"error":"not_found"})
        except ValueError as e: return self.send(404,{"error":str(e)})
    def do_POST(self):
        path=urlparse(self.path).path
        if not self.authorized(): return self.send(401,{"error":"unauthorized"})
        try:
            data=self.body()
            if path=="/v1/iso8583/pack": return self.send(200,{"message":iso8583_pack(data.get("mti"),data.get("fields",{}))})
            if path=="/v1/iso20022/pain001": return self.send(200,pain001(data),"application/xml")
            with connect() as d:
                if path=="/v1/accounts":
                    aid=str(uuid.uuid4()); owner=str(data.get("owner","")).strip()
                    if not owner or len(owner)>100: raise ValueError("invalid_owner")
                    opening=data.get("opening_balance_minor",0)
                    if not isinstance(opening,int) or isinstance(opening,bool) or opening<0: raise ValueError("invalid_opening_balance")
                    d.execute("INSERT INTO accounts(id,owner) VALUES(?,?)",(aid,owner))
                    if opening: d.execute("INSERT INTO ledger(txid,account_id,amount_minor,kind) VALUES(?,?,?,?)",(str(uuid.uuid4()),aid,opening,"opening"))
                    return self.send(201,{"id":aid,"owner":owner,"balance_minor":opening,"currency":"RON"})
                if path=="/v1/cards":
                    aid=data.get("account_id"); account(d,aid)
                    cid=str(uuid.uuid4()); token="umn_tok_"+uuid.uuid4().hex
                    label=str(data.get("label","UMN virtual card")).strip()[:60] or "UMN virtual card"
                    d.execute("INSERT INTO cards(id,account_id,label,token) VALUES(?,?,?,?)",(cid,aid,label,token))
                    return self.send(201,{"id":cid,"token":token,"status":"active","note":"synthetic token only"})
                if path=="/v1/cards/block":
                    cur=d.execute("UPDATE cards SET status='blocked' WHERE id=? AND status='active'",(data.get("card_id"),))
                    if not cur.rowcount: raise ValueError("active_card_not_found")
                    return self.send(200,{"status":"blocked"})
                if path=="/v1/store/products":
                    name=str(data.get("name","")).strip()[:100]; price=data.get("price_minor")
                    if not name or not isinstance(price,int) or isinstance(price,bool) or price<=0: raise ValueError("invalid_product")
                    pid=str(uuid.uuid4()); d.execute("INSERT INTO products(id,name,price_minor) VALUES(?,?,?)",(pid,name,price))
                    return self.send(201,{"id":pid,"name":name,"price_minor":price})
                if path=="/v1/store/orders":
                    aid=data.get("account_id"); pid=data.get("product_id"); qty=data.get("quantity",1); account(d,aid)
                    if not isinstance(qty,int) or isinstance(qty,bool) or qty<1 or qty>99: raise ValueError("invalid_quantity")
                    p=d.execute("SELECT * FROM products WHERE id=? AND active=1",(pid,)).fetchone()
                    if not p: raise ValueError("product_not_found")
                    total=p["price_minor"]*qty; tx=post(d,"store_purchase",total,src=aid,ref=pid); oid=str(uuid.uuid4())
                    d.execute("INSERT INTO orders(id,account_id,product_id,product_name,quantity,amount_minor,status) VALUES(?,?,?,?,?,?,?)",(oid,aid,pid,p["name"],qty,total,"paid"))
                    return self.send(201,{"order_id":oid,"transaction_id":tx,"status":"paid","amount_minor":total})
                if path=="/v1/subscriptions/full":
                    aid=data.get("account_id"); account(d,aid); fee=1000
                    tx=post(d,"umn_full_subscription",fee,src=aid,ref="UMN-FULL-monthly-simulated")
                    d.execute("INSERT INTO subscriptions(account_id,status,monthly_fee_minor,updated_at) VALUES(?,'active',?,CURRENT_TIMESTAMP) ON CONFLICT(account_id) DO UPDATE SET status='active',monthly_fee_minor=excluded.monthly_fee_minor,updated_at=CURRENT_TIMESTAMP",(aid,fee))
                    return self.send(201,{"status":"active","monthly_fee_minor":fee,"transaction_id":tx})
                if path=="/v1/transfers":
                    tx=post(d,"transfer",data.get("amount_minor"),data.get("from_account"),data.get("to_account"),ref=data.get("reference"))
                    return self.send(201,{"transaction_id":tx,"status":"approved"})
                if path=="/v1/atm/withdraw":
                    tx=post(d,"atm_withdrawal",data.get("amount_minor"),src=data.get("account_id"),ref=data.get("terminal_id"))
                    return self.send(201,{"transaction_id":tx,"status":"approved"})
                if path=="/v1/pos/purchase":
                    tx=post(d,"pos_purchase",data.get("amount_minor"),src=data.get("account_id"),merchant=data.get("merchant_id"))
                    return self.send(201,{"transaction_id":tx,"status":"approved"})
                if path=="/v1/pos/refund":
                    old=d.execute("SELECT * FROM transactions WHERE id=?",(data.get("transaction_id"),)).fetchone()
                    if not old or old["kind"]!="pos_purchase" or old["status"]!="approved": raise ValueError("purchase_not_refundable")
                    d.execute("UPDATE transactions SET status='refunded' WHERE id=?",(old["id"],))
                    refund=str(uuid.uuid4()); d.execute("INSERT INTO transactions(id,kind,status,amount_minor,to_account,merchant_id,reference) VALUES(?,?,?,?,?,?,?)",(refund,"pos_refund","approved",old["amount_minor"],old["from_account"],old["merchant_id"],old["id"]))
                    d.execute("INSERT INTO ledger(txid,account_id,amount_minor,kind) VALUES(?,?,?,?)",(refund,old["from_account"],old["amount_minor"],"pos_refund"))
                    return self.send(201,{"transaction_id":refund,"status":"approved"})
            return self.send(404,{"error":"not_found"})
        except (ValueError,TypeError,KeyError,json.JSONDecodeError) as e:
            return self.send(400,{"error":str(e)})
        except Exception:
            return self.send(500,{"error":"internal_error"})
    def log_message(self,*args): pass

if __name__=="__main__":
    if not API_KEY: raise SystemExit("Set UMN_FINANCE_API_KEY to a non-empty secret before starting.")
    init()
    ThreadingHTTPServer((HOST,PORT),Handler).serve_forever()
