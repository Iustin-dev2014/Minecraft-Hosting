"""Owner-facing UMN Website Hosting API (isolated tenant data)."""
import hashlib, json, re, secrets, sqlite3, time
from pathlib import Path
from flask import Blueprint, request, jsonify, session

SIMPLE = {
"custom_title":"Titlu personalizat","custom_description":"Descriere SEO","theme":"Temă vizuală","navigation":"Meniu de navigare","favicon":"Favicon","contact":"Secțiune contact","images":"Imagini","links":"Linkuri externe","minecraft_status":"Stare server Minecraft publică","minecraft_version":"Versiune Minecraft publică","minecraft_players":"Număr jucători public","maintenance":"Pagină mentenanță","custom_404":"Pagină 404","analytics":"Statistici agregate","language":"Limbă","social":"Previzualizare social media","downloads":"Linkuri de descărcare","footer":"Subsol personalizat","cookie_notice":"Notificare cookie","csp":"Politică CSP strictă","compression":"Compresie","cache":"Cache","visibility":"Vizibilitate publică","redirects":"Redirecționări"}
ADVANCED = {
"visitor_start":"Solicitare pornire Minecraft","visitor_stop":"Solicitare oprire Minecraft","visitor_restart":"Solicitare restart Minecraft","start_queue":"Coadă solicitări pornire","custom_domain":"Domeniu personalizat","headers":"Antete HTTP","nonce_csp":"CSP cu nonce","embeds":"Embed-uri sigure","password_pages":"Pagini protejate","ip_rules":"Reguli IP","rate_limit":"Limitare trafic","ddos":"Integrare protecție DDoS","tls_policy":"Politică TLS","redirect_rules":"Reguli redirecționare","quotas":"Limite resurse","scheduled":"Publicare programată","versions":"Istoric versiuni","forms":"Formulare","webhooks":"Webhook-uri semnate","backups":"Backup și restaurare","audit":"Export audit","errors":"Pagini eroare","logs":"Jurnale acces","origin_lock":"Blocare origin","security":"Antete securitate"}
RESERVED={"admin","api","auth","mail","dns","status","www","dashboard","minecraft","umn","root","support","billing","license","licenses","assets","static","cdn","vpn","tailscale"}
bp=Blueprint("umn_website_portal",__name__)
def _db():
 p=Path("server-data/website-hosting");p.mkdir(parents=True,exist_ok=True)
 c=sqlite3.connect(p/"websites.sqlite3",timeout=10);c.row_factory=sqlite3.Row
 c.execute("""CREATE TABLE IF NOT EXISTS sites(id TEXT PRIMARY KEY,owner TEXT NOT NULL,label TEXT NOT NULL UNIQUE,title TEXT NOT NULL,html TEXT NOT NULL,config TEXT NOT NULL,status TEXT NOT NULL,license_hash TEXT NOT NULL,expires INTEGER NOT NULL,created INTEGER NOT NULL,updated INTEGER NOT NULL)""")
 c.execute("""CREATE TABLE IF NOT EXISTS licenses(hash TEXT PRIMARY KEY,owner TEXT NOT NULL,kind TEXT NOT NULL,expires INTEGER NOT NULL,used INTEGER NOT NULL DEFAULT 0,created INTEGER NOT NULL)""")
 c.commit();return c
def _owner():
 u=str(session.get("username") or "")
 if not u:return None
 return u
def _label(v):
 x=str(v or "").strip().lower()
 if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",x) or x in RESERVED:return None
 return x
def _safe_html(s):
 s=str(s or "")
 if len(s.encode())>400000:return None
 s=re.sub(r"(?is)<(script|style|iframe|object|embed|form|svg|math)\\b[^>]*>.*?</\\1\\s*>","",s)
 s=re.sub(r"(?is)\\s+on[a-z]+\\s*=\\s*(?:\"[^\"]*\"|'[^']*'|[^\\s>]+)","",s)
 s=re.sub(r"(?is)\\s+(href|src)\\s*=\\s*([\"'])\\s*javascript:.*?\\2","",s)
 return s
def _json_error(msg,code=400):return jsonify(ok=False,error=msg),code
@bp.get("/api/website/catalog")
def catalog():
 if not _owner():return _json_error("Login required",401)
 return jsonify(simple=SIMPLE,advanced=ADVANCED,limits={"trial_days":14,"max_sites":1})
@bp.get("/api/website/sites")
def sites():
 if not _owner():return _json_error("Login required",401)
 c=_db();rows=c.execute("SELECT id,label,title,status,expires,created,updated FROM sites WHERE owner=? ORDER BY created DESC",(_owner(),)).fetchall();c.close()
 return jsonify(sites=[dict(x) for x in rows])
@bp.post("/api/website/trial")
def trial():
 if not _owner():return _json_error("Login required",401)
 # Trial key is issued only after the caller confirms that an UMN mailbox exists.
 d=request.get_json(silent=True) or {}
 if d.get("mailbox_verified") is not True:return _json_error("Creează mai întâi o căsuță UMN Mail.",409)
 c=_db();existing=c.execute("SELECT 1 FROM licenses WHERE owner=? AND kind='trial'",(_owner(),)).fetchone()
 if existing:c.close();return _json_error("Perioada de probă a fost deja revendicată.",409)
 raw="".join(str(secrets.randbelow(10)) for _ in range(25));digest=hashlib.sha256(raw.encode()).hexdigest();exp=int(time.time())+14*86400
 c.execute("INSERT INTO licenses(hash,owner,kind,expires,created) VALUES(?,?,?,?,?)",(digest,_owner(),"trial",exp,int(time.time())));c.commit();c.close()
 return jsonify(ok=True,license=raw,expires=exp,days=14,features="trial"),201
@bp.post("/api/website/redeem")
def redeem():
 if not _owner():return _json_error("Login required",401)
 d=request.get_json(silent=True) or {};raw=re.sub(r"\\D","",str(d.get("license","")))
 if len(raw)!=25:return _json_error("Licența trebuie să conțină exact 25 de cifre.")
 digest=hashlib.sha256(raw.encode()).hexdigest();c=_db();row=c.execute("SELECT * FROM licenses WHERE hash=? AND owner=?", (digest,_owner())).fetchone()
 if not row or row["expires"]<=int(time.time()):c.close();return _json_error("Licență invalidă, expirată sau atribuită altui cont.",402)
 c.execute("UPDATE licenses SET used=1 WHERE hash=?",(digest,));c.commit();c.close();return jsonify(ok=True,expires=row["expires"],kind=row["kind"])
@bp.post("/api/website/sites")
def create_site():
 if not _owner():return _json_error("Login required",401)
 d=request.get_json(silent=True) or {};label=_label(d.get("label"))
 if not label:return _json_error("Numele domeniului este invalid sau rezervat.")
 c=_db();lic=c.execute("SELECT * FROM licenses WHERE owner=? AND expires>? ORDER BY expires DESC LIMIT 1",(_owner(),int(time.time()))).fetchone()
 if not lic:c.close();return _json_error("Activează o licență UMN Website Hosting.",402)
 if c.execute("SELECT COUNT(*) FROM sites WHERE owner=?",(_owner(),)).fetchone()[0]>= (1 if lic["kind"]=="trial" else 3):c.close();return _json_error("Ai atins limita de site-uri a licenței.",409)
 site=secrets.token_urlsafe(16);now=int(time.time())
 try:c.execute("INSERT INTO sites VALUES(?,?,?,?,?,?,?,?,?,?,?)",(site,_owner(),label,label,"<main><h1>Bun venit pe site-ul meu!</h1><p>Editează această pagină din UMN Website Hosting.</p></main>","{}", "draft",lic["hash"],lic["expires"],now,now));c.commit()
 except sqlite3.IntegrityError:c.close();return _json_error("Acest hostname este deja rezervat.",409)
 c.close();return jsonify(ok=True,id=site,hostname=label+".umn.internal",status="draft"),201
@bp.get("/api/website/sites/<site>")
def get_site(site):
 if not _owner():return _json_error("Login required",401)
 c=_db();r=c.execute("SELECT * FROM sites WHERE id=? AND owner=?",(site,_owner())).fetchone();c.close()
 if not r:return _json_error("Site inexistent.",404)
 x=dict(r);x["config"]=json.loads(x.pop("config"));x.pop("license_hash",None);return jsonify(site=x)
@bp.put("/api/website/sites/<site>")
def update_site(site):
 if not _owner():return _json_error("Login required",401)
 d=request.get_json(silent=True) or {};clean=_safe_html(d.get("html",""))
 if clean is None:return _json_error("Pagina depășește limita de 400 KB.")
 title=str(d.get("title",""))[:120];cfg=d.get("config",{})
 if not isinstance(cfg,dict) or set(cfg)-set(SIMPLE)-set(ADVANCED):return _json_error("Configurație invalidă.")
 c=_db();cur=c.execute("UPDATE sites SET title=?,html=?,config=?,updated=? WHERE id=? AND owner=?",(title or "Site UMN",clean,json.dumps(cfg),int(time.time()),site,_owner()))
 if cur.rowcount!=1:c.close();return _json_error("Site inexistent.",404)
 c.commit();c.close();return jsonify(ok=True,sanitized=True)
@bp.post("/api/website/sites/<site>/publish")
def publish(site):
 if not _owner():return _json_error("Login required",401)
 c=_db();cur=c.execute("UPDATE sites SET status='published',updated=? WHERE id=? AND owner=?",(int(time.time()),site,_owner()))
 if cur.rowcount!=1:c.close();return _json_error("Site inexistent.",404)
 c.commit();c.close();return jsonify(ok=True,status="published",note="DNS/TLS provisioning must be completed by Admin before external hostname routing.")
@bp.delete("/api/website/sites/<site>")
def delete(site):
 if not _owner():return _json_error("Login required",401)
 c=_db();cur=c.execute("DELETE FROM sites WHERE id=? AND owner=?",(site,_owner()))
 if cur.rowcount!=1:c.close();return _json_error("Site inexistent.",404)
 c.commit();c.close();return jsonify(ok=True,deleted=True)
