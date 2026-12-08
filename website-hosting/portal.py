"""Owner-facing UMN Website Hosting API (isolated tenant data)."""
import gzip, hashlib, html, ipaddress, json, os, re, requests, secrets, sqlite3, time
from pathlib import Path
from html.parser import HTMLParser
import threading
from urllib.parse import urlparse
from flask import Blueprint, Response, redirect, request, jsonify, session, render_template_string

SIMPLE = {
"custom_title":"Titlu personalizat","custom_description":"Descriere SEO","seo":"Robots și metadate SEO","theme":"Temă vizuală","navigation":"Meniu de navigare","favicon":"Favicon","contact":"Secțiune contact","images":"Imagini","links":"Linkuri externe","minecraft_status":"Stare server Minecraft publică","minecraft_version":"Versiune Minecraft publică","minecraft_players":"Număr jucători public","maintenance":"Pagină mentenanță","custom_404":"Pagină 404","analytics":"Statistici agregate","language":"Limbă","social":"Previzualizare social media","downloads":"Linkuri de descărcare","footer":"Subsol personalizat","cookie_notice":"Notificare cookie","csp":"Politică CSP strictă","compression":"Compresie","cache":"Cache","visibility":"Vizibilitate publică","redirects":"Redirecționări"}
ADVANCED = {
"visitor_start":"Solicitare pornire Minecraft","visitor_stop":"Solicitare oprire Minecraft","visitor_restart":"Solicitare restart Minecraft","start_queue":"Coadă solicitări pornire","custom_domain":"Domeniu personalizat","headers":"Antete HTTP","nonce_csp":"CSP cu nonce","embeds":"Embed-uri sigure","password_pages":"Pagini protejate","ip_rules":"Reguli IP","rate_limit":"Limitare trafic","ddos":"Integrare protecție DDoS","tls_policy":"Politică TLS","redirect_rules":"Reguli redirecționare","quotas":"Limite resurse","scheduled":"Publicare programată","versions":"Istoric versiuni","forms":"Formulare","webhooks":"Webhook-uri semnate","backups":"Backup și restaurare","audit":"Export audit","errors":"Pagini eroare","logs":"Jurnale acces","origin_lock":"Blocare origin","security":"Antete securitate"}
RESERVED={"admin","api","auth","mail","dns","status","www","dashboard","minecraft","umn","root","support","billing","license","licenses","assets","static","cdn","vpn","tailscale"}
bp=Blueprint("umn_website_portal",__name__)
_RATE_LOCK=threading.RLock()
_RATE_BUCKETS={}
def _db():
 p=Path("server-data/website-hosting");p.mkdir(parents=True,exist_ok=True)
 c=sqlite3.connect(p/"websites.sqlite3",timeout=10);c.row_factory=sqlite3.Row
 c.execute("""CREATE TABLE IF NOT EXISTS sites(id TEXT PRIMARY KEY,owner TEXT NOT NULL,label TEXT NOT NULL UNIQUE,title TEXT NOT NULL,html TEXT NOT NULL,config TEXT NOT NULL,status TEXT NOT NULL,license_hash TEXT NOT NULL,expires INTEGER NOT NULL,created INTEGER NOT NULL,updated INTEGER NOT NULL)""")
 c.execute("""CREATE TABLE IF NOT EXISTS licenses(hash TEXT PRIMARY KEY,owner TEXT NOT NULL,kind TEXT NOT NULL,expires INTEGER NOT NULL,used INTEGER NOT NULL DEFAULT 0,created INTEGER NOT NULL,license_id TEXT NOT NULL DEFAULT '',features TEXT NOT NULL DEFAULT '[]')""")
 columns=[x[1] for x in c.execute("PRAGMA table_info(licenses)").fetchall()]
 if "license_id" not in columns:c.execute("ALTER TABLE licenses ADD COLUMN license_id TEXT NOT NULL DEFAULT ''")
 if "features" not in columns:c.execute("ALTER TABLE licenses ADD COLUMN features TEXT NOT NULL DEFAULT '[]'")
 if "recipient" not in columns:c.execute("ALTER TABLE licenses ADD COLUMN recipient TEXT NOT NULL DEFAULT ''")
 c.execute("CREATE TABLE IF NOT EXISTS site_views(site_id TEXT PRIMARY KEY,views INTEGER NOT NULL DEFAULT 0)")
 c.execute("CREATE TABLE IF NOT EXISTS site_versions(site_id TEXT NOT NULL,version INTEGER NOT NULL,title TEXT NOT NULL,html TEXT NOT NULL,config TEXT NOT NULL,created INTEGER NOT NULL,PRIMARY KEY(site_id,version))")
 c.execute("CREATE TABLE IF NOT EXISTS site_audit(id INTEGER PRIMARY KEY AUTOINCREMENT,site_id TEXT NOT NULL,owner TEXT NOT NULL,action TEXT NOT NULL,created INTEGER NOT NULL)")
 c.execute("CREATE TABLE IF NOT EXISTS website_drafts(owner TEXT NOT NULL,draft_id TEXT NOT NULL,payload TEXT NOT NULL,updated INTEGER NOT NULL,PRIMARY KEY(owner,draft_id))")
 c.commit();return c
def _owner():
 u=str(session.get("username") or "")
 if not u:return None
 return u
def _label(v):
 x=str(v or "").strip().lower()
 if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",x) or x in RESERVED:return None
 return x
class _SafeHTML(HTMLParser):
 ALLOWED=set("a abbr article aside b blockquote br caption code dd div dl dt em figcaption figure h1 h2 h3 h4 hr i img li main nav ol p section small span strong sub sup table tbody td th thead tr u ul".split())
 VOID={"br","hr","img"}
 DROP={"script","style","iframe","object","embed","form","input","button","svg","math"}
 ATTRS={"class","id","title","alt","width","height","colspan","rowspan"}
 def __init__(self):
  super().__init__(convert_charrefs=True);self.out=[];self.skip=[]
 def handle_starttag(self,tag,attrs):
  if self.skip:
   if tag in self.DROP:self.skip.append(tag)
   return
  if tag in self.DROP:self.skip.append(tag);return
  if tag not in self.ALLOWED:return
  safe=[]
  for key,value in attrs:
   if value is None:continue
   if key in self.ATTRS:safe.append(f' {key}="{html.escape(value,quote=True)}"')
   elif tag=="a" and key=="href":
    u=urlparse(value)
    if (value.startswith("/") and not value.startswith("//")) or (u.scheme=="https" and u.netloc):
     safe.append(f' href="{html.escape(value,quote=True)}" rel="noopener noreferrer"')
   elif tag=="img" and key=="src":
    u=urlparse(value)
    if (value.startswith("/") and not value.startswith("//")) or (u.scheme=="https" and u.netloc):
     safe.append(f' src="{html.escape(value,quote=True)}"')
   elif tag=="a" and key=="download":
    safe.append(" download")
  self.out.append("<"+tag+"".join(safe)+">")
 def handle_endtag(self,tag):
  if self.skip:
   if tag==self.skip[-1]:self.skip.pop()
   return
  if tag in self.ALLOWED and tag not in self.VOID:self.out.append("</"+tag+">")
 def handle_data(self,data):
  if not self.skip:self.out.append(html.escape(data))
def _safe_html(s):
 s=str(s or "")
 if len(s.encode())>400000:return None
 parser=_SafeHTML()
 try:parser.feed(s);parser.close()
 except Exception:return None
 return "".join(parser.out)
def _admin_request(action, payload=None, method="POST"):
 instance_id=str(os.environ.get("UMN_INSTANCE_ID","")).strip()
 if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{5,100}",instance_id):
  raise RuntimeError("Instanța UMN nu are o identitate verificată.")
 admin_ip=str(os.environ.get("UMN_ADMIN_TAILSCALE_IP","")).strip()
 try:
  address=ipaddress.ip_address(admin_ip)
  if address.version!=4 or address not in ipaddress.ip_network("100.64.0.0/10"):raise ValueError()
 except ValueError:
  raise RuntimeError("Adresa privată Tailscale a Admin nu este disponibilă.")
 base=os.environ.get("UMN_ADMIN_API_BASE","https://api.umn.internal:8443").rstrip("/")
 ca=os.environ.get("UMN_ROOT_CA_CERT","")
 verify=ca if base.startswith("https://") and ca and Path(ca).is_file() else True
 url=base+"/api/v2/"+instance_id+"/api/website/"+action
 try:
  response=requests.request(method,url,json=payload or {},headers={"Accept":"application/json"},timeout=10,verify=verify)
 except requests.RequestException as primary_exc:
  # Keep a private Tailscale fallback if the api.umn.internal HTTPS listener is temporarily unavailable.
  fallback="http://"+admin_ip+":8787/api/v2/"+instance_id+"/api/website/"+action
  try:
   response=requests.request(method,fallback,json=payload or {},headers={"Accept":"application/json"},timeout=10,verify=True)
   url=fallback
  except requests.RequestException as fallback_exc:
   raise RuntimeError("API v2 indisponibil pe "+url+" ("+type(primary_exc).__name__+": "+str(primary_exc)+") și pe fallback-ul privat "+fallback+" ("+type(fallback_exc).__name__+": "+str(fallback_exc)+").") from fallback_exc
 try:
  data=response.json()
 except Exception as exc:
  raise RuntimeError("Admin API v2 răspuns invalid pentru "+url+"; tip="+type(exc).__name__+": "+str(exc)) from exc
 if not response.ok or data.get("ok") is not True:
  raise RuntimeError("Admin API v2 "+str(response.status_code)+" pentru "+url+": "+str(data.get("error") or "solicitarea a fost respinsă."))
 return data

def _sync_remote_state():
 data=_admin_request("state",method="GET")
 c=_db();owner=_owner();now=int(time.time())
 by_id={}
 for lic in data.get("licenses",[]):
  license_id=str(lic.get("license_id") or "")
  if not license_id:continue
  digest=hashlib.sha256(license_id.encode()).hexdigest()
  by_id[license_id]=(digest,lic)
  c.execute("INSERT OR REPLACE INTO licenses(hash,owner,kind,expires,used,created,license_id,features,recipient) VALUES(?,?,?,?,1,?,?,?,?)",
   (digest,owner,str(lic.get("kind") or "custom"),int(lic.get("expires_at") or 0),int(lic.get("created_at") or now),license_id,json.dumps(lic.get("features") or []),str(lic.get("recipient") or "")))
 for site in data.get("sites",[]):
  site_id=str(site.get("site_id") or "");license_id=str(site.get("license_id") or "")
  if not site_id or not license_id:continue
  item=by_id.get(license_id)
  if not item:continue
  digest,lic=item
  hostname=str(site.get("hostname") or "")
  label=hostname[:-len(".umn.internal")] if hostname.endswith(".umn.internal") else ""
  if not _label(label):continue
  c.execute("INSERT OR REPLACE INTO sites(id,owner,label,title,html,config,status,license_hash,expires,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
   (site_id,owner,label,str(site.get("title") or label),str(site.get("html") or ""),json.dumps(site.get("config") or {}),str(site.get("status") or "draft"),digest,int(lic.get("expires_at") or 0),int(site.get("created_at") or now),int(site.get("updated_at") or now)))
 c.commit();c.close()
 return data

def require_owner_feature(feature):
 if not _owner():return jsonify(ok=False,error="Login required"),401
 try:_sync_remote_state()
 except Exception as exc:return jsonify(ok=False,error="Admin entitlement check failed: "+str(exc)),503
 c=_db()
 rows=c.execute("SELECT features,expires FROM licenses WHERE owner=? AND expires>? ORDER BY created DESC",(_owner(),int(time.time()))).fetchall()
 c.close()
 if not any(feature in json.loads(row["features"] or "[]") for row in rows):
  return jsonify(ok=False,error="Această acțiune necesită funcția "+feature+" în licența Website Hosting."),403
 return None

def _json_error(msg,code=400):return jsonify(ok=False,error=msg),code

@bp.route("/api/website/drafts/<draft_id>", methods=["GET","PUT","DELETE"])
def website_draft(draft_id):
 if not _owner():return _json_error("Login required",401)
 if not re.fullmatch(r"[a-f0-9]{32}",str(draft_id)):return _json_error("Identificator de draft invalid.",404)
 c=_db()
 if request.method=="GET":
  row=c.execute("SELECT payload FROM website_drafts WHERE owner=? AND draft_id=?",(_owner(),draft_id)).fetchone()
  c.close()
  return jsonify(draft=json.loads(row["payload"]) if row else {})
 if request.method=="DELETE":
  c.execute("DELETE FROM website_drafts WHERE owner=? AND draft_id=?",(_owner(),draft_id))
  c.commit();c.close()
  return jsonify(ok=True,deleted=True)
 d=request.get_json(silent=True) or {}
 cfg=d.get("config",{})
 if not isinstance(cfg,dict) or set(cfg)-set(SIMPLE)-set(ADVANCED) or any(type(v) is not bool for v in cfg.values()):
  c.close();return _json_error("Configurația draftului este invalidă.")
 page_html=str(d.get("html") or "")
 if len(page_html.encode("utf-8"))>400000:
  c.close();return _json_error("Draftul depășește limita de 400 KB.")
 try:step=max(1,min(5,int(d.get("step",1))))
 except (TypeError,ValueError):step=1
 payload={"label":str(d.get("label") or "")[:63],"title":str(d.get("title") or "")[:120],
          "html":page_html,"config":cfg,"step":step}
 c.execute("INSERT INTO website_drafts(owner,draft_id,payload,updated) VALUES(?,?,?,?) ON CONFLICT(owner,draft_id) DO UPDATE SET payload=excluded.payload,updated=excluded.updated",
           (_owner(),draft_id,json.dumps(payload,ensure_ascii=False),int(time.time())))
 c.commit();c.close()
 return jsonify(ok=True,saved=True,updated=int(time.time()))
@bp.get("/api/website/catalog")
def catalog():
 if not _owner():return _json_error("Login required",401)
 trial_features=["custom_title","custom_description","seo","theme","navigation","favicon","contact","images","links","minecraft_status","minecraft_version","minecraft_players","maintenance","custom_404","analytics","language","social","downloads","footer","cookie_notice","csp","compression","cache","visibility","redirects","visitor_start","visitor_stop","visitor_restart","versions","audit"]
 try:remote=_sync_remote_state()
 except Exception as exc:return _json_error("Nu pot sincroniza licențele din Admin: "+str(exc),503)
 active=[x for x in remote.get("licenses",[]) if int(x.get("expires_at") or 0)>int(time.time())]
 enabled=sorted({feature for item in active for feature in item.get("features",[])}) if active else trial_features
 return jsonify(simple=SIMPLE,advanced=ADVANCED,enabled_features=enabled,trial_features=trial_features,limits={"trial_days":14,"max_sites":1})
@bp.get("/api/website/health")
def website_health():
 if not _owner():return _json_error("Login required",401)
 try:
  remote=_admin_request("health",method="GET")
  if remote.get("service")!="umn-website-registry":return _json_error("Admin health response mismatch.",502)
  c=_db()
  integrity=c.execute("PRAGMA quick_check").fetchone()[0]
  local_sites=c.execute("SELECT COUNT(*) FROM sites WHERE owner=?",(_owner(),)).fetchone()[0]
  c.close()
  if integrity!="ok":return _json_error("Website database integrity check failed.",503)
  return jsonify(ok=True,portal="ready",admin=remote,database="ok",local_sites=local_sites,checked_at=int(time.time()))
 except Exception as exc:
  return _json_error("Website Hosting health check failed: "+str(exc),503)

@bp.get("/api/website/sites")
def sites():
 if not _owner():return _json_error("Login required",401)
 try:_sync_remote_state()
 except Exception as exc:return _json_error("Nu pot restaura website-urile din Admin: "+str(exc),503)
 c=_db();rows=c.execute("SELECT id,label,title,status,expires,created,updated,config FROM sites WHERE owner=? ORDER BY created DESC",(_owner(),)).fetchall();c.close()
 return jsonify(sites=[dict(x) for x in rows])
@bp.post("/api/website/trial")
def trial():
 if not _owner():return _json_error("Login required",401)
 try:result=_admin_request("trial")
 except Exception as exc:return _json_error(str(exc),503)
 return jsonify(ok=True,license=result["license"],expires=result["expires"],days=result["days"],features=result.get("features",[])),201
@bp.post("/api/website/redeem")
def redeem():
 if not _owner():return _json_error("Login required",401)
 d=request.get_json(silent=True) or {};raw=re.sub(r"\D","",str(d.get("license","")))
 if len(raw)!=25:return _json_error("Licența trebuie să conțină exact 25 de cifre.")
 try:claims=_admin_request("redeem",{"license":raw})
 except Exception as exc:return _json_error(str(exc),402)
 digest=hashlib.sha256(raw.encode()).hexdigest();c=_db()
 c.execute("INSERT OR REPLACE INTO licenses(hash,owner,kind,expires,used,created,license_id,features,recipient) VALUES(?,?,?,?,1,?,?,?,?)",
           (digest,_owner(),claims["kind"],int(claims["expires"]),int(time.time()),claims["license_id"],json.dumps(claims.get("features",[])),claims.get("recipient","")))
 c.commit();c.close()
 return jsonify(ok=True,expires=claims["expires"],kind=claims["kind"],features=claims.get("features",[]),max_sites=claims.get("max_sites",1))
@bp.post("/api/website/sites")
def create_site():
 if not _owner():return _json_error("Login required",401)
 d=request.get_json(silent=True) or {};label=_label(d.get("label"))
 if not label:return _json_error("Numele domeniului este invalid sau rezervat.")
 c=_db();lic=c.execute("SELECT * FROM licenses WHERE owner=? AND expires>? ORDER BY created DESC LIMIT 1",(_owner(),int(time.time()))).fetchone()
 if not lic:c.close();return _json_error("Activează o licență UMN Website Hosting.",402)
 if c.execute("SELECT COUNT(*) FROM sites WHERE owner=?",(_owner(),)).fetchone()[0]>= (1 if lic["kind"]=="trial" else 3):c.close();return _json_error("Ai atins limita de site-uri a licenței.",409)
 try:
  reserved=_admin_request("register",{"label":label,"license_id":lic["license_id"]})
 except Exception as exc:
  c.close();return _json_error(str(exc),503)
 site=reserved["site_id"];now=int(time.time())
 try:c.execute("INSERT INTO sites VALUES(?,?,?,?,?,?,?,?,?,?,?)",(site,_owner(),label,label,"<main><h1>Bun venit pe site-ul meu!</h1><p>Editează această pagină din UMN Website Hosting.</p></main>","{}", "draft",lic["hash"],lic["expires"],now,now));c.execute("INSERT INTO site_audit(site_id,owner,action,created) VALUES(?,?,?,?)",(site,_owner(),"created",now));c.commit()
 except sqlite3.IntegrityError:
  c.close()
  try:_admin_request("sites/"+site,{},method="DELETE")
  except Exception:pass
  return _json_error("Acest hostname este deja rezervat.",409)
 c.close();return jsonify(ok=True,id=site,hostname=reserved["hostname"],status="draft",classification=reserved["classification"]),201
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
 c=_db();site_row=c.execute("SELECT license_hash FROM sites WHERE id=? AND owner=?",(site,_owner())).fetchone()
 if not site_row:c.close();return _json_error("Site inexistent.",404)
 lic=c.execute("SELECT features,expires FROM licenses WHERE hash=? AND owner=?",(site_row["license_hash"],_owner())).fetchone()
 if not lic or int(lic["expires"])<=int(time.time()):c.close();return _json_error("Licența site-ului a expirat.",402)
 allowed=set(json.loads(lic["features"] or "[]"))
 source=str(d.get("html","")).lower()
 if set(cfg)-allowed:c.close();return _json_error("Configurația conține funcții care nu sunt incluse în licență.",403)
 if "<img" in source and "images" not in allowed:c.close();return _json_error("Imaginile necesită funcția Images.",403)
 if "<a " in source and "links" not in allowed:c.close();return _json_error("Linkurile necesită funcția Links.",403)
 if " download" in source and "downloads" not in allowed:c.close();return _json_error("Descărcările necesită funcția Downloads.",403)
 if "server minecraft" in source and not ({"minecraft_status","minecraft_version","minecraft_players"} & allowed):c.close();return _json_error("Cardul Minecraft necesită funcțiile publice Minecraft.",403)
 if cfg.get("versions"):
  previous=c.execute("SELECT title,html,config FROM sites WHERE id=? AND owner=?",(site,_owner())).fetchone()
  next_version=c.execute("SELECT COALESCE(MAX(version),0)+1 AS n FROM site_versions WHERE site_id=?",(site,)).fetchone()["n"]
  if previous:c.execute("INSERT INTO site_versions VALUES(?,?,?,?,?,?)",(site,next_version,previous["title"],previous["html"],previous["config"],int(time.time())))
 try:
  _admin_request("sites/"+site+"/content",{"title":title or "Site UMN","html":clean,"config":cfg},method="PUT")
 except Exception as exc:
  c.close();return _json_error("Nu am putut salva conținutul durabil în Admin: "+str(exc),503)
 cur=c.execute("UPDATE sites SET title=?,html=?,config=?,updated=? WHERE id=? AND owner=?",(title or "Site UMN",clean,json.dumps(cfg),int(time.time()),site,_owner()))
 if cur.rowcount!=1:c.close();return _json_error("Site inexistent.",404)
 c.execute("INSERT INTO site_audit(site_id,owner,action,created) VALUES(?,?,?,?)",(site,_owner(),"updated",int(time.time())))
 c.commit();c.close();return jsonify(ok=True,sanitized=True,enabled_features=sorted(allowed))
@bp.get("/api/website/sites/<site>/versions")
def site_versions(site):
 if not _owner():return _json_error("Login required",401)
 c=_db();row=c.execute("SELECT license_hash FROM sites WHERE id=? AND owner=?",(site,_owner())).fetchone()
 if not row:c.close();return _json_error("Site inexistent.",404)
 lic=c.execute("SELECT features FROM licenses WHERE hash=? AND owner=?",(row["license_hash"],_owner())).fetchone()
 if not lic or "versions" not in json.loads(lic["features"] or "[]"):c.close();return _json_error("Istoricul versiunilor necesită funcția Advanced Versions.",403)
 rows=c.execute("SELECT version,title,created FROM site_versions WHERE site_id=? ORDER BY version DESC",(site,)).fetchall()
 c.close();return jsonify(versions=[dict(x) for x in rows])


@bp.post("/api/website/sites/<site>/versions/<int:version>/restore")
def site_restore_version(site,version):
 if not _owner():return _json_error("Login required",401)
 c=_db();row=c.execute("SELECT license_hash FROM sites WHERE id=? AND owner=?",(site,_owner())).fetchone()
 if not row:c.close();return _json_error("Site inexistent.",404)
 lic=c.execute("SELECT features FROM licenses WHERE hash=? AND owner=?",(row["license_hash"],_owner())).fetchone()
 if not lic or "versions" not in json.loads(lic["features"] or "[]"):c.close();return _json_error("Restaurarea versiunilor necesită funcția Advanced Versions.",403)
 snap=c.execute("SELECT title,html,config FROM site_versions WHERE site_id=? AND version=?",(site,version)).fetchone()
 if not snap:c.close();return _json_error("Versiunea nu există.",404)
 current=c.execute("SELECT title,html,config FROM sites WHERE id=?",(site,)).fetchone()
 next_version=c.execute("SELECT COALESCE(MAX(version),0)+1 AS n FROM site_versions WHERE site_id=?",(site,)).fetchone()["n"]
 c.execute("INSERT INTO site_versions VALUES(?,?,?,?,?,?)",(site,next_version,current["title"],current["html"],current["config"],int(time.time())))
 c.execute("UPDATE sites SET title=?,html=?,config=?,updated=? WHERE id=?",(snap["title"],snap["html"],snap["config"],int(time.time()),site))
 c.execute("INSERT INTO site_audit(site_id,owner,action,created) VALUES(?,?,?,?)",(site,_owner(),"restored-version-"+str(version),int(time.time())))
 c.commit();c.close();return jsonify(ok=True,restored=version)


@bp.get("/api/website/sites/<site>/analytics")
def site_analytics(site):
 if not _owner():return _json_error("Login required",401)
 c=_db();row=c.execute("SELECT license_hash FROM sites WHERE id=? AND owner=?",(site,_owner())).fetchone()
 if not row:c.close();return _json_error("Site inexistent.",404)
 lic=c.execute("SELECT features FROM licenses WHERE hash=? AND owner=?",(row["license_hash"],_owner())).fetchone()
 if not lic or "analytics" not in json.loads(lic["features"] or "[]"):c.close();return _json_error("Statistici agregate indisponibile în licență.",403)
 views=c.execute("SELECT views FROM site_views WHERE site_id=?",(site,)).fetchone()
 c.close();return jsonify(views=int(views["views"]) if views else 0)


@bp.get("/api/website/sites/<site>/audit")
def site_audit(site):
 if not _owner():return _json_error("Login required",401)
 c=_db();row=c.execute("SELECT license_hash FROM sites WHERE id=? AND owner=?",(site,_owner())).fetchone()
 if not row:c.close();return _json_error("Site inexistent.",404)
 lic=c.execute("SELECT features FROM licenses WHERE hash=? AND owner=?",(row["license_hash"],_owner())).fetchone()
 if not lic or "audit" not in json.loads(lic["features"] or "[]"):c.close();return _json_error("Exportul audit necesită funcția Advanced Audit.",403)
 rows=c.execute("SELECT action,created FROM site_audit WHERE site_id=? ORDER BY id DESC LIMIT 100",(site,)).fetchall()
 c.close();return jsonify(events=[dict(x) for x in rows])


@bp.post("/api/website/sites/<site>/change-product")
def change_product(site):
 if not _owner():return _json_error("Login required",401)
 d=request.get_json(silent=True) or {};raw=re.sub(r"\D","",str(d.get("license","")))
 if len(raw)!=25:return _json_error("Licența trebuie să conțină exact 25 de cifre.")
 c=_db();row=c.execute("SELECT id,config FROM sites WHERE id=? AND owner=?",(site,_owner())).fetchone()
 if not row:c.close();return _json_error("Site inexistent.",404)
 try:
  claims=_admin_request("redeem",{"license":raw})
  _admin_request("sites/"+site+"/change-license",{"license_id":claims["license_id"]})
 except Exception as exc:
  c.close();return _json_error(str(exc),402)
 digest=hashlib.sha256(raw.encode()).hexdigest()
 c.execute("INSERT OR REPLACE INTO licenses(hash,owner,kind,expires,used,created,license_id,features,recipient) VALUES(?,?,?,?,1,?,?,?,?)",
           (digest,_owner(),claims["kind"],int(claims["expires"]),int(time.time()),claims["license_id"],json.dumps(claims.get("features",[])),claims.get("recipient","")))
 allowed=set(claims.get("features",[]))
 site_config=json.loads(row["config"] or "{}")
 site_config={k:v for k,v in site_config.items() if k in allowed}
 c.execute("UPDATE sites SET license_hash=?,expires=?,config=?,updated=? WHERE id=? AND owner=?",
           (digest,int(claims["expires"]),json.dumps(site_config),int(time.time()),site,_owner()))
 c.execute("INSERT INTO site_audit(site_id,owner,action,created) VALUES(?,?,?,?)",(site,_owner(),"changed-product",int(time.time())))
 c.commit();c.close()
 return jsonify(ok=True,kind=claims["kind"],expires=claims["expires"],features=claims.get("features",[]))


@bp.post("/api/website/sites/<site>/publish")
def publish(site):
 if not _owner():return _json_error("Login required",401)
 c=_db();row=c.execute("SELECT * FROM sites WHERE id=? AND owner=?",(site,_owner())).fetchone()
 if not row:c.close();return _json_error("Site inexistent.",404)
 try:_admin_request("sites/"+site+"/publish",{},method="POST")
 except Exception as exc:c.close();return _json_error(str(exc),503)
 c.execute("UPDATE sites SET status='published',updated=? WHERE id=? AND owner=?",(int(time.time()),site,_owner()))
 c.execute("INSERT INTO site_audit(site_id,owner,action,created) VALUES(?,?,?,?)",(site,_owner(),"published",int(time.time())))
 c.commit();c.close();return jsonify(ok=True,status="published",hostname=row["label"]+".umn.internal",classification="umn-user-website")
@bp.delete("/api/website/sites/<site>")
def delete(site):
 if not _owner():return _json_error("Login required",401)
 c=_db();row=c.execute("SELECT id FROM sites WHERE id=? AND owner=?",(site,_owner())).fetchone()
 if not row:c.close();return _json_error("Site inexistent.",404)
 try:_admin_request("sites/"+site,{},method="DELETE")
 except Exception as exc:c.close();return _json_error(str(exc),503)
 c.execute("INSERT INTO site_audit(site_id,owner,action,created) VALUES(?,?,?,?)",(site,_owner(),"deleted",int(time.time())))
 c.execute("DELETE FROM sites WHERE id=? AND owner=?",(site,_owner()));c.commit();c.close();return jsonify(ok=True,deleted=True)

@bp.before_app_request
def _serve_private_tenant_website():
 host=str(request.host or '').split(':',1)[0].strip().lower()
 if not host.endswith('.umn.internal') or host.count('.')!=2:return None
 label=host[:-len('.umn.internal')]
 if _label(label) is None:return None
 if request.scheme!='https':return redirect('https://'+host+request.full_path,code=308)
 try:
  site=_admin_request("resolve/"+label,method="GET")
 except Exception as exc:
  if "published_site_not_found" in str(exc):
   return None
  return Response("Website registry temporarily unavailable",status=503,mimetype="text/plain")
 cfg=site.get("config") if isinstance(site.get("config"),dict) else {}
 site_id=str(site.get("site_id") or "")
 if "visibility" in cfg and cfg.get("visibility") is False:
  return Response("Website is not publicly visible",status=404,mimetype="text/plain")
 if cfg.get("origin_lock"):
  try:
   client_ip=ipaddress.ip_address(str(request.remote_addr or ""))
   if client_ip.version!=4 or client_ip not in ipaddress.ip_network("100.64.0.0/10"):
    return Response("Origin access denied",status=403,mimetype="text/plain")
  except ValueError:
   return Response("Origin access denied",status=403,mimetype="text/plain")
 if cfg.get("redirects") and request.path=="/index.html":
  return redirect("/",code=301)
 c=_db()
 if cfg.get("rate_limit") or cfg.get("ddos"):
  key=(host,str(request.remote_addr or "unknown"));now=int(time.time())
  with _RATE_LOCK:
   recent=[x for x in _RATE_BUCKETS.get(key,[]) if now-x<60]
   if len(recent)>=120:
    c.close()
    return Response("Too many requests",status=429,mimetype="text/plain")
   recent.append(now);_RATE_BUCKETS[key]=recent
 c.execute("INSERT INTO site_views(site_id,views) VALUES(?,1) ON CONFLICT(site_id) DO UPDATE SET views=views+1",(site_id,))
 views=c.execute("SELECT views FROM site_views WHERE site_id=?",(site_id,)).fetchone()['views']
 c.close()
 title=html.escape(site.get('title') or 'UMN Website')
 head=['<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">']
 head.append('<title>'+title+'</title>')
 if cfg.get('custom_description'):head.append('<meta name="description" content="'+title+'">')
 if cfg.get('favicon'):head.append('<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 64 64%22%3E%3Crect width=%2264%22 height=%2264%22 rx=%2214%22 fill=%22%231b6ec2%22/%3E%3Ctext x=%2232%22 y=%2244%22 font-size=%2240%22 text-anchor=%22middle%22 fill=%22white%22%3EU%3C/text%3E%3C/svg%3E">')
 if cfg.get('seo'):head.append('<meta name="robots" content="index,follow">')
 if cfg.get('social'):head.append('<meta property="og:title" content="'+title+'">')
 if cfg.get('theme'):
  head.append('<style>body{margin:0;background:#0b1424;color:#edf4ff;font:16px system-ui;line-height:1.65}main{max-width:980px;margin:36px auto;padding:24px}a{color:#70c8ff}img{max-width:100%;height:auto;border-radius:12px}footer{margin-top:42px;padding:24px;text-align:center;color:#91a2c2;border-top:1px solid #293b5c}</style>')
 head.append('</head><body>')
 content=site.get('html') or ''
 if cfg.get('maintenance'):content='<main><h1>Revenim în curând</h1><p>Website-ul este în mentenanță.</p></main>'
 if cfg.get('navigation'):content='<nav><a href="/">Acasă</a> · <a href="#main">Conținut</a></nav>'+content
 if cfg.get('minecraft_status') or cfg.get('minecraft_version') or cfg.get('minecraft_players'):
  try:
   info=requests.get('http://127.0.0.1:8080/api/website/public-minecraft',timeout=3).json()
   parts=['<section><h2>Server Minecraft</h2>']
   if cfg.get('minecraft_version'):parts.append('<p>Versiune: '+html.escape(str(info.get('version','Unknown')) )+'</p>')
   if cfg.get('minecraft_status'):parts.append('<p>Stare: '+html.escape(str(info.get('status','unknown')) )+'</p>')
   if cfg.get('minecraft_players'):parts.append('<p>Jucători: '+html.escape(str(info.get('players_online','—')) )+'/'+html.escape(str(info.get('max_players','—')) )+'</p>')
   parts.append('</section>')
   content+=''.join(parts)
  except Exception:pass
 if cfg.get('contact') and site.get('recipient'):
  content+='<p><a href="mailto:'+html.escape(site.get('recipient',''),quote=True)+'">Contactează proprietarul</a></p>'
 if cfg.get('footer'):content+='<footer>Website găzduit privat de UMN Website Hosting</footer>'
 if cfg.get('cookie_notice'):content+='<aside>Acest website poate utiliza cookie-uri tehnice necesare funcționării.</aside>'
 if cfg.get('analytics'):content+='<small>Vizualizări: '+str(views)+'</small>'
 status=200
 if cfg.get('custom_404') and request.path not in {'/','/index.html'}:
  content='<main><h1>404 — Pagina nu a fost găsită</h1></main>';status=404
 response=Response(''.join(head)+content+'</body></html>',status=status,mimetype='text/html; charset=utf-8')
 response.headers['X-UMN-Website-Classification']='umn-user-website'
 response.headers['X-Content-Type-Options']='nosniff'
 response.headers['Referrer-Policy']='strict-origin-when-cross-origin'
 response.headers['Content-Security-Policy']="default-src 'self' https: data:; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
 response.headers['Strict-Transport-Security']='max-age=31536000'
 if cfg.get('headers') or cfg.get('security'):response.headers['Permissions-Policy']='camera=(), microphone=(), geolocation=()'
 response.headers['Cache-Control']='public, max-age=60' if cfg.get('cache') else 'private, no-store'
 if cfg.get('compression') and 'gzip' in request.headers.get('Accept-Encoding',''):
  response.set_data(gzip.compress(response.get_data()))
  response.headers['Content-Encoding']='gzip'
  response.headers['Vary']='Accept-Encoding'
 return response


@bp.get("/website/trial/processing/<token>")
def website_trial_processing(token):
 if not _owner():return "Login required",401
 if not re.fullmatch(r"[A-Za-z0-9_-]{32,64}",str(token)):return "Invalid processing token",404
 return render_template_string("""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Processing</title><style>*{box-sizing:border-box}body{margin:0;min-height:100vh;background:#fff;color:#111;display:grid;place-items:center;font:16px Arial,sans-serif}.wrap{text-align:center}.dots span{display:inline-block;animation:pulse 1s infinite;font-size:28px}.dots span:nth-child(2){animation-delay:.15s}.dots span:nth-child(3){animation-delay:.3s}@keyframes pulse{0%,80%,100%{opacity:.15}40%{opacity:1}}</style><main class="wrap"><h1>Processing</h1><p>Verifying your UMN Mail mailbox and preparing your trial license</p><div class="dots"><span>.</span><span>.</span><span>.</span></div></main><script>const csrf={{csrf|tojson}};async function run(){try{const a=await fetch('/api/website/trial',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:'{}'});const d=await a.json();if(!a.ok)throw Error(d.error||'Trial request failed');const b=await fetch('/api/website/redeem',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify({license:d.license})});const r=await b.json();if(!b.ok)throw Error(r.error||'License activation failed');sessionStorage.setItem('umnWebsiteTrialKey',d.license);sessionStorage.setItem('umnWebsiteTrialResult','success')}catch(e){sessionStorage.setItem('umnWebsiteTrialResult','error');sessionStorage.setItem('umnWebsiteTrialError',e.message)}const draft=new URLSearchParams(location.search).get('draft');const target=draft?'/website/creator/'+draft:'/website';setTimeout(()=>location.replace(target+'?trial='+sessionStorage.getItem('umnWebsiteTrialResult')),3000)}run();</script></html>""",csrf=session.get("csrf",""))


@bp.get("/website/portal.js")
def website_portal_js():
 if not _owner():
  return Response("Owner authentication required.", status=401, mimetype="text/plain")
 source = render_template_string(r"""const csrf={{csrf|tojson}};let cfg={},cat={},currentSite=null,draftId=null,draftLoaded=false,currentStep=1,draftTimer=null;const portalChannel=typeof BroadcastChannel!=="undefined"?new BroadcastChannel("umn-website-hosting"):null;if(portalChannel)portalChannel.addEventListener("message",e=>{if(e.data==="refresh")load()});async function req(url,data,method){const verb=method||(data?'POST':'GET'),controller=new AbortController(),timer=setTimeout(()=>controller.abort(),10000);try{let r;try{r=await fetch(url,{method:verb,headers:{'Accept':'application/json','Content-Type':'application/json','X-CSRF-Token':csrf},body:data?JSON.stringify(data):undefined,credentials:'same-origin',cache:'no-store',signal:controller.signal})}catch(e){if(e.name==='AbortError')throw Error('TIMEOUT după 10 secunde · '+verb+' '+url+' · solicitarea nu a primit răspuns în intervalul permis.');throw Error('NETWORK ERROR · '+verb+' '+url+' · '+e.name+': '+e.message)}let raw=await r.text(),d;try{d=raw?JSON.parse(raw):{}}catch(e){throw Error('INVALID JSON · '+verb+' '+url+' · HTTP '+r.status+' '+r.statusText+' · răspuns: '+raw.slice(0,700))}if(!r.ok)throw Error('HTTP ERROR · '+verb+' '+url+' · HTTP '+r.status+' '+r.statusText+' · '+String(d.error||d.message||raw).slice(0,700));return d}finally{clearTimeout(timer)}}function go(n){currentStep=n;for(let i=1;i<=5;i++)document.getElementById('s'+i).classList.toggle('hidden',i!==n);document.getElementById('step').textContent='Pasul '+n+' din 5';scheduleDraftSave()}function openCreator(){const id=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');const tab=window.open('/website/creator/'+id,'_blank');if(tab)tab.opener=null;else msg('Browserul a blocat fila nouă. Permite pop-up-uri pentru dashboard.')}async function saveDraft(){if(!draftId||!draftLoaded)return;const payload={label:document.getElementById('label').value,title:document.getElementById('title').value,html:document.getElementById('html').value,config:cfg,step:currentStep};try{await req('/api/website/drafts/'+draftId,payload,'PUT')}catch(e){msg('Draftul nu a putut fi salvat automat: '+e.message)}}function scheduleDraftSave(){if(!draftId||!draftLoaded)return;if(draftTimer)clearTimeout(draftTimer);draftTimer=setTimeout(saveDraft,450)}async function wizard(){try{cat=await req('/api/website/catalog');for(let [id,items] of [['simple',cat.simple],['advanced',cat.advanced]]){let root=document.getElementById(id);root.innerHTML='';for(let [k,v] of Object.entries(items)){let l=document.createElement('label'),c=document.createElement('input');c.type='checkbox';c.checked=cfg[k]===true;c.disabled=!cat.enabled_features.includes(k);if(c.disabled&&cfg[k])delete cfg[k];c.onchange=()=>{cfg[k]=c.checked;scheduleDraftSave()};l.append(c,document.createTextNode(' '+v+(c.disabled?' · necesită licență superioară':'')));root.append(l)}}if(draftId&&!draftLoaded){const saved=await req('/api/website/drafts/'+draftId);const d=saved.draft||{};if(d.label)document.getElementById('label').value=d.label;if(d.title)document.getElementById('title').value=d.title;if(typeof d.html==='string')document.getElementById('html').value=d.html;cfg=d.config||cfg;currentStep=Number(d.step)||1;draftLoaded=true}document.getElementById('wiz').classList.remove('hidden');go(draftId?currentStep:1);updatePreview()}catch(e){msg("EROARE LA DESCHIDEREA CREATORULUI · "+e.name+": "+e.message)}}async function verify(){try{await req('/api/owner/password/verify',{password:ownerpass.value});ownerpass.value='';go(5)}catch(e){msg(e.message)}}async function trial(){try{let m=await req('/api/umn/mail');if(!m.active)throw Error('Creează mai întâi o căsuță UMN Mail.');await saveDraft();let token=Array.from(crypto.getRandomValues(new Uint8Array(24)),b=>b.toString(16).padStart(2,'0')).join('');sessionStorage.setItem('umnWebsiteDraft',JSON.stringify({label:label.value,title:title.value,html:html.value,cfg:cfg}));location.href='/website/trial/processing/'+token+(draftId?'?draft='+draftId:'')}catch(e){msg(e.message)}}async function redeem(){try{await saveDraft();await req('/api/website/redeem',{license:license.value.replace(/\\D/g,'')});let d=await req('/api/website/sites',{label:label.value});currentSite=d.id;await req('/api/website/sites/'+d.id,{title:title.value,html:html.value,config:cfg},'PUT');await req('/api/website/sites/'+d.id+'/publish',{});if(draftId)await req('/api/website/drafts/'+draftId,{},'DELETE');if(portalChannel)portalChannel.postMessage('refresh');const tls=await refreshWebsiteTls();msg('Website publicat: https://'+d.hostname+' · '+tls);wiz.classList.add('hidden');currentSite=null;load()}catch(e){msg(e.message)}}async function load(){const root=document.getElementById('sites');root.textContent='Se verifică portalul, baza de date și conexiunea securizată cu Admin…';try{await req('/api/website/health');let d=await req('/api/website/sites');root.innerHTML='';if(!Array.isArray(d.sites))throw Error('Răspuns invalid: lista de website-uri lipsește.');for(let x of d.sites){let row=document.createElement('div');row.className='card';let name=document.createElement('strong');name.textContent=x.label+'.umn.internal · '+x.status;row.append(name);let edit=document.createElement('button');edit.textContent='Editează';edit.onclick=()=>editSite(x.id);row.append(edit);let publish=document.createElement('button');publish.textContent='Publică website';publish.onclick=()=>publishSite(x.id);row.append(publish);let change=document.createElement('button');change.textContent='Change product';change.onclick=()=>changeProduct(x.id);row.append(change);let del=document.createElement('button');del.textContent='Șterge';del.onclick=()=>deleteSite(x.id);row.append(del);let options={};try{options=JSON.parse(x.config||'{}')}catch(e){}for(let [feature,action,label] of [['visitor_start','start','Pornește serverul'],['visitor_stop','stop','Oprește serverul'],['visitor_restart','restart','Repornește serverul']]){if(options[feature]===true){let control=document.createElement('button');control.textContent=label;control.onclick=()=>serverAction(action);row.append(control)}}if(options.analytics){let stats=document.createElement('button');stats.textContent='Statistici';stats.onclick=async()=>{try{let v=await req('/api/website/sites/'+x.id+'/analytics');msg('Vizualizări agregate: '+v.views)}catch(e){msg(e.message)}};row.append(stats)}if(options.versions){let versions=document.createElement('button');versions.textContent='Versiuni';versions.onclick=async()=>{try{let v=await req('/api/website/sites/'+x.id+'/versions');let choice=prompt('Versiuni disponibile: '+v.versions.map(z=>z.version+' — '+z.title).join(', ')+'\\nIntrodu numărul versiunii de restaurat:');if(choice)await req('/api/website/sites/'+x.id+'/versions/'+choice+'/restore',{});load()}catch(e){msg(e.message)}};row.append(versions)}if(options.audit){let audit=document.createElement('button');audit.textContent='Audit';audit.onclick=async()=>{try{let v=await req('/api/website/sites/'+x.id+'/audit');msg('Evenimente audit: '+v.events.length)}catch(e){msg(e.message)}};row.append(audit)}document.getElementById('sites').append(row)}}catch(e){root.textContent='Nu s-a putut încărca lista: '+e.message+' · Reîncearcă după verificarea conexiunii cu Admin.'}}
async function editSite(id){try{let d=await req('/api/website/sites/'+id);currentSite=id;title.value=d.site.title;html.value=d.site.html;cfg=d.site.config||{};wiz.classList.remove('hidden');await wizard();go(2);updatePreview()}catch(e){msg(e.message)}}
async function refreshWebsiteTls(){try{const d=await req('/api/website/certificates/refresh',{});return d.message||'HTTPS reînnoit'}catch(e){return 'HTTPS în așteptare: '+e.message}}async function publishSite(id){try{await req('/api/website/sites/'+id+'/publish',{});const tls=await refreshWebsiteTls();msg('Website publicat: https://'+(await req('/api/website/sites')).sites.find(x=>x.id===id).label+'.umn.internal · '+tls);load()}catch(e){msg(e.message)}}
async function changeProduct(id){const key=prompt('Introdu cheia UMN Website Hosting de 25 de cifre:');if(!key)return;try{const d=await req('/api/website/sites/'+id+'/change-product',{license:key});msg('Produsul site-ului a fost schimbat: '+d.kind.toUpperCase());load()}catch(e){msg(e.message)}}
async function serverAction(action){try{let d=await req('/api/'+action,{});msg(d.message||'Comandă trimisă către Minecraft Hosting.')}catch(e){msg(e.message)}}
async function deleteSite(id){if(!confirm('Ștergi definitiv acest website?'))return;try{await req('/api/website/sites/'+id,{},'DELETE');const tls=await refreshWebsiteTls();msg('Website șters; hostname eliberat. '+tls);load()}catch(e){msg(e.message)}}
async function saveExisting(){if(!currentSite){try{await saveDraft();msg('Progresul creatorului a fost salvat automat.');updatePreview()}catch(e){msg(e.message)}return}try{await req('/api/website/sites/'+currentSite,{title:title.value,html:html.value,config:cfg},'PUT');msg('Modificările au fost salvate.');updatePreview();}catch(e){msg(e.message)}}
function updatePreview(){const frame=document.getElementById('sitePreview');if(frame)frame.srcdoc=html.value;scheduleDraftSave()}
function addImage(){const url=imageUrl.value.trim();if(!url.startsWith('https://'))return msg('Imaginea trebuie să folosească HTTPS.');html.value+='\n<img src="'+url.replace(/"/g,'%22')+'" alt="'+(imageAlt.value||'Imagine').replace(/"/g,'')+'">';updatePreview()}
function addLink(){const url=linkUrl.value.trim();if(!url.startsWith('https://'))return msg('Linkul trebuie să folosească HTTPS.');html.value+='\n<p><a href="'+url.replace(/"/g,'%22')+'">'+(linkText.value||url).replace(/</g,'&lt;')+'</a></p>';updatePreview()}
function addDownload(){const url=downloadUrl.value.trim();if(!url.startsWith('https://'))return msg('Fișierul trebuie să folosească HTTPS.');html.value+='\\n<p><a href="'+url.replace(/"/g,'%22')+'" download>'+(downloadText.value||'Descarcă fișierul').replace(/</g,'&lt;')+'</a></p>';updatePreview()}
async function addMinecraftInfo(){try{const r=await fetch('/api/website/public-minecraft',{cache:'no-store'});const d=await r.json();if(!r.ok)throw Error('Nu am putut citi informațiile publice Minecraft.');const players=d.players_online===null?'necunoscut':d.players_online;const max=d.max_players===null?'necunoscut':d.max_players;html.value+='\n<section><h2>Server Minecraft</h2><p>Versiune: '+String(d.version)+'</p><p>Stare: '+String(d.status)+'</p><p>Jucători: '+players+'/'+max+'</p></section>';updatePreview();msg('Au fost adăugate numai informații publice, fără date de administrare.')}catch(e){msg(e.message)}}
function msg(t){document.getElementById('msg').textContent=t}window.addEventListener('error',e=>msg('JAVASCRIPT ERROR · '+(e.message||'eroare necunoscută')+' · '+(e.filename||'')+':'+(e.lineno||'')));window.addEventListener('unhandledrejection',e=>msg('PROMISE ERROR · '+String(e.reason&&e.reason.message||e.reason)));document.getElementById('sites').textContent='JavaScript pornit · verific conexiunea Website Hosting…';load();const creatorParts=location.pathname.split('/');const creatorMatch=creatorParts.length===4&&creatorParts[1]==='website'&&creatorParts[2]==='creator'&&/^[a-f0-9]{32}$/.test(creatorParts[3]);if(creatorMatch){draftId=creatorParts[3];document.getElementById('portalCard').classList.add('hidden');document.getElementById('wiz').classList.remove('hidden');}['label','title'].forEach(id=>document.getElementById(id).addEventListener('input',scheduleDraftSave));const trialResult=new URLSearchParams(location.search).get('trial');if(trialResult){const draft=JSON.parse(sessionStorage.getItem('umnWebsiteDraft')||'{}');if(draft.label)label.value=draft.label;if(draft.title)title.value=draft.title;if(draft.html)html.value=draft.html;cfg=draft.cfg||{};if(trialResult==='success'){license.value=sessionStorage.getItem('umnWebsiteTrialKey')||'';msg('🎉 Trial gratuit de 14 zile activat și trimis în UMN Mail: 30 din 50 de funcții — toate cele simple și 5 avansate.');wizard().then(()=>go(5))}else{msg(sessionStorage.getItem('umnWebsiteTrialError')||'Trial-ul nu a putut fi activat.')}}if(creatorMatch&&trialResult!=='success')wizard();""", csrf=session.get("csrf", ""))
 response = Response(source, mimetype="application/javascript; charset=utf-8")
 response.headers["Cache-Control"] = "no-store"
 response.headers["X-Content-Type-Options"] = "nosniff"
 return response


@bp.get("/website")
@bp.get("/website/creator/<draft_id>")
def website_page(draft_id=None):
 if not _owner():return "Login required",401
 page = render_template_string("""<!doctype html><html lang="ro"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>UMN Website Hosting</title><style>body{margin:0;background:#07111f;color:#eef5ff;font:16px system-ui}main{max-width:980px;margin:35px auto;padding:20px}.card{background:#101f33;border:1px solid #28435f;border-radius:16px;padding:20px;margin:14px 0}input,textarea,button{font:inherit;border-radius:9px;padding:12px;margin:6px 0;max-width:100%}input,textarea{background:#081526;color:white;border:1px solid #34516e;width:95%}button{background:#2878d0;color:white;border:0;cursor:pointer}.muted{color:#a7bad0}.hidden{display:none}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:8px}.grid label{background:#0b192a;padding:10px;border-radius:8px}pre{white-space:pre-wrap}</style><main><h1>🌐 UMN Website Hosting</h1><p class="muted">Website-urile utilizatorilor sunt izolate și marcate separat de serviciile UMN.</p><div class="card" id="portalCard"><button onclick="openCreator()">＋ Creează website</button><div id="sites">Se inițializează interfața JavaScript; verific încărcarea componentelor…</div></div><div id="wiz" class="card hidden"><p id="step">Pasul 1 din 5</p><div id="s1"><h2>1. Alege hostname</h2><input id="label" placeholder="site-ul-meu" oninput="scheduleDraftSave()"><span>.umn.internal</span><button onclick="go(2)">Următorul</button></div><div id="s2" class="hidden"><h2>2. Funcții simple și avansate</h2><h3>Funcții simple (25)</h3><div id="simple" class="grid"></div><h3>Funcții avansate (25)</h3><div id="advanced" class="grid"></div><button onclick="go(3)">Următorul</button></div><div id="s3" class="hidden"><h2>3. Editor vizual</h2><input id="title" value="Site-ul meu UMN" placeholder="Titlul paginii" oninput="scheduleDraftSave()"><div class="grid"><label>Imagine HTTPS<input id="imageUrl" placeholder="https://example.com/image.jpg"></label><label>Text alternativ<input id="imageAlt" placeholder="Descriere imagine"></label><button onclick="addImage()">＋ Adaugă imagine</button><label>Link HTTPS<input id="linkUrl" placeholder="https://example.com"></label><label>Text link<input id="linkText" placeholder="Deschide pagina"></label><button onclick="addLink()">＋ Adaugă link</button><label>Fișier de descărcat (HTTPS)<input id="downloadUrl" placeholder="https://example.com/file.zip"></label><label>Nume descărcare<input id="downloadText" placeholder="Descarcă fișierul"></label><button onclick="addDownload()">＋ Adaugă descărcare</button><button onclick="addMinecraftInfo()">＋ Adaugă informații publice Minecraft</button></div><textarea id="html" rows="12" oninput="updatePreview()"><main><h1>Bun venit!</h1><p>Acesta este site-ul meu.</p></main></textarea><iframe id="sitePreview" sandbox="" title="Previzualizare website" style="display:block;width:100%;height:240px;background:white;border:1px solid #34516e;border-radius:10px"></iframe><p class="muted">Editorul filtrează HTML-ul. Scripturile, formularele active și conținutul executabil nu sunt permise. Poți continua configurarea ulterior.</p><button onclick="saveExisting()">Salvează modificările</button><button onclick="go(4)">Sari peste / Următorul</button></div><div id="s4" class="hidden"><h2>4. Confirmă parola Minecraft Hosting Owner</h2><input id="ownerpass" type="password" placeholder="Parola Owner"><button onclick="verify()">Confirmă</button></div><div id="s5" class="hidden"><h2>5. Licență</h2><input id="license" maxlength="25" inputmode="numeric" placeholder="25 cifre"><button onclick="redeem()">Activează licența și creează site-ul</button><hr><p>Nu ai o licență?</p><button onclick="trial()">Nu am o licență</button><p class="muted">Trial-ul este emis central de Admin, livrat în UMN Mail și verificat la activare; Admin verifică mailbox-ul, emite licența și o trimite prin UMN Mail. Hostname-ul este rezervat în DNS-ul privat UMN; certificatul HTTPS depinde de configurarea TLS a instanței.</p></div><p id="msg" role="status"></p></div></main><script src="/website/portal.js" defer onerror="document.getElementById('sites').textContent='SCRIPT LOAD ERROR · /website/portal.js nu a putut fi încărcat de browser. Verifică sesiunea Owner și ruta statică.'"></script></html>""",csrf=session.get("csrf",""))
 response=Response(page,mimetype="text/html; charset=utf-8")
 response.headers["Content-Security-Policy"]="default-src 'self' https: data:; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' https: data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'self'; form-action 'self'"
 response.headers["X-Content-Type-Options"]="nosniff"
 response.headers["Referrer-Policy"]="strict-origin-when-cross-origin"
 response.headers["Cache-Control"]="no-store"
 return response


# --- UMN Bank: private, owner-session-authenticated sandbox ---
def _bank_db():
    root = Path("server-data/umn-bank")
    root.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(root / "bank.sqlite3", timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS bank_accounts(
        owner TEXT PRIMARY KEY, account_id TEXT NOT NULL UNIQUE,
        balance_minor INTEGER NOT NULL DEFAULT 0,
        demo_credit_used INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS bank_cards(
        card_id TEXT PRIMARY KEY, owner TEXT NOT NULL, network TEXT NOT NULL,
        pan TEXT NOT NULL, status TEXT NOT NULL, created INTEGER NOT NULL,
        UNIQUE(owner, network))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS bank_ledger(
        id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL,
        kind TEXT NOT NULL, amount_minor INTEGER NOT NULL,
        reference TEXT NOT NULL, created INTEGER NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS bank_licenses(
        owner TEXT PRIMARY KEY, plan TEXT NOT NULL, status TEXT NOT NULL,
        expires INTEGER NOT NULL, invoice TEXT NOT NULL)""")
    conn.commit()
    return conn

def _bank_get_account(conn, owner):
    row = conn.execute("SELECT * FROM bank_accounts WHERE owner=?", (owner,)).fetchone()
    if row:
        return row
    account_id = "UMN-" + secrets.token_hex(6).upper()
    conn.execute("INSERT INTO bank_accounts(owner,account_id,created) VALUES(?,?,?)",
                 (owner, account_id, int(time.time())))
    return conn.execute("SELECT * FROM bank_accounts WHERE owner=?", (owner,)).fetchone()

@bp.get("/api/bank/overview")
def bank_overview():
    owner = _owner()
    if not owner: return _json_error("Login required", 401)
    conn = _bank_db()
    account = _bank_get_account(conn, owner)
    cards = [dict(x) for x in conn.execute(
        "SELECT card_id,network,substr(pan,-4) AS last4,status,created FROM bank_cards WHERE owner=? ORDER BY created",
        (owner,)).fetchall()]
    ledger = [dict(x) for x in conn.execute(
        "SELECT kind,amount_minor,reference,created FROM bank_ledger WHERE owner=? ORDER BY id DESC LIMIT 25",
        (owner,)).fetchall()]
    license_row = conn.execute(
        "SELECT plan,status,expires,invoice FROM bank_licenses WHERE owner=?", (owner,)).fetchone()
    conn.commit()
    conn.close()
    return jsonify(ok=True, account={"id": account["account_id"],
        "balance_minor": account["balance_minor"], "currency": "RON"},
        cards=cards, transactions=ledger,
        license=dict(license_row) if license_row else None,
        mode="UMN_INTERNAL_SANDBOX")

@bp.post("/api/bank/demo-credit")
def bank_demo_credit():
    owner = _owner()
    if not owner: return _json_error("Login required", 401)
    conn = _bank_db()
    account = _bank_get_account(conn, owner)
    if account["demo_credit_used"]:
        conn.close()
        return _json_error("Creditul demonstrativ unic a fost deja folosit.", 409)
    amount = 100000
    now = int(time.time())
    conn.execute("UPDATE bank_accounts SET balance_minor=balance_minor+?,demo_credit_used=1 WHERE owner=?",
                 (amount, owner))
    conn.execute("INSERT INTO bank_ledger(owner,kind,amount_minor,reference,created) VALUES(?,?,?,?,?)",
                 (owner, "DEMO_CREDIT", amount, "UMN-DEMO-1000-RON", now))
    conn.commit()
    conn.close()
    return jsonify(ok=True, message="Credit demonstrativ de 1.000,00 RON adăugat. Nu sunt bani reali.")

@bp.post("/api/bank/cards")
def bank_create_test_card():
    owner = _owner()
    if not owner: return _json_error("Login required", 401)
    data = request.get_json(silent=True) or {}
    network = str(data.get("network") or "").upper()
    if network not in ("VISA", "MASTERCARD"):
        return _json_error("Rețeaua trebuie să fie VISA sau MASTERCARD.")
    conn = _bank_db()
    _bank_get_account(conn, owner)
    if conn.execute("SELECT 1 FROM bank_cards WHERE owner=? AND network=?", (owner, network)).fetchone():
        conn.close()
        return _json_error("Ai deja un card de test pentru această rețea.", 409)
    # Public test PANs only. These are not issued cards and cannot access payment rails.
    pan = "4111111111111111" if network == "VISA" else "5555555555554444"
    card_id = "UMN-CARD-" + secrets.token_hex(5).upper()
    now = int(time.time())
    conn.execute("INSERT INTO bank_cards(card_id,owner,network,pan,status,created) VALUES(?,?,?,?,?,?)",
                 (card_id, owner, network, pan, "ACTIVE_TEST", now))
    conn.execute("INSERT INTO bank_ledger(owner,kind,amount_minor,reference,created) VALUES(?,?,?,?,?)",
                 (owner, "TEST_CARD_CREATED", 0, card_id, now))
    conn.commit()
    conn.close()
    return jsonify(ok=True, card={"id": card_id, "network": network, "number": pan,
        "status": "ACTIVE_TEST", "mode": "TEST ONLY",
        "notice": "Număr public de test; nu este emis de Visa/Mastercard și nu poate fi folosit în afara UMN."}), 201

@bp.post("/api/bank/cards/block")
def bank_block_test_card():
    owner = _owner()
    if not owner: return _json_error("Login required", 401)
    data = request.get_json(silent=True) or {}
    card_id = str(data.get("card_id") or "")
    conn = _bank_db()
    cur = conn.execute("UPDATE bank_cards SET status='BLOCKED' WHERE card_id=? AND owner=?",
                       (card_id, owner))
    conn.commit()
    conn.close()
    if not cur.rowcount: return _json_error("Cardul nu a fost găsit.", 404)
    return jsonify(ok=True, status="BLOCKED")

@bp.post("/api/bank/license/checkout")
def bank_license_checkout():
    owner = _owner()
    if not owner: return _json_error("Login required", 401)
    conn = _bank_db()
    account = _bank_get_account(conn, owner)
    now = int(time.time())
    current = conn.execute("SELECT status,expires FROM bank_licenses WHERE owner=?", (owner,)).fetchone()
    if current and current["status"] == "ACTIVE" and current["expires"] > now:
        conn.close()
        return _json_error("Licența UMN Full este deja activă.", 409)
    price = 1000
    if account["balance_minor"] < price:
        conn.close()
        return _json_error("Sold insuficient. Adaugă credit demonstrativ în modul de test.", 402)
    invoice = "UMN-TEST-" + secrets.token_hex(5).upper()
    expires = now + 30 * 24 * 60 * 60
    conn.execute("UPDATE bank_accounts SET balance_minor=balance_minor-? WHERE owner=?", (price, owner))
    conn.execute("INSERT INTO bank_ledger(owner,kind,amount_minor,reference,created) VALUES(?,?,?,?,?)",
                 (owner, "LICENSE_TEST_PAYMENT", -price, invoice, now))
    conn.execute("""INSERT INTO bank_licenses(owner,plan,status,expires,invoice)
        VALUES(?,?,?,?,?) ON CONFLICT(owner) DO UPDATE SET
        plan=excluded.plan,status='ACTIVE',expires=excluded.expires,invoice=excluded.invoice""",
        (owner, "UMN Full · 30 zile", "ACTIVE", expires, invoice))
    conn.commit()
    conn.close()
    return jsonify(ok=True, invoice=invoice, test_address="UMN-TEST://invoice/" + invoice,
        charged_minor=price, currency="RON", expires=expires, status="ACTIVE",
        message="Licență de test activată. Plata este internă UMN, fără bani reali.")

@bp.get("/bank")
def bank_page():
    if not _owner(): return redirect("/login")
    page = r'''<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>UMN Bank</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#0b1220;color:#e8eefc;font:15px system-ui}main{max-width:980px;margin:32px auto;padding:18px}.panel,.metric{background:#151f32;border:1px solid #293852;border-radius:16px;padding:18px;margin:12px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px}.muted{color:#aab8cf}.big{font-size:25px;font-weight:700;margin-top:8px}button{background:#3b82f6;color:white;border:0;border-radius:9px;padding:11px 14px;margin:5px;cursor:pointer}button.secondary{background:#334155}.item{padding:12px;border-bottom:1px solid #293852;overflow-wrap:anywhere}code{color:#93c5fd}a{color:#93c5fd}#notice{white-space:pre-wrap;color:#a7f3d0}.warn{color:#fbbf24}
</style></head><body><main><p><a href="/">← Minecraft Hosting</a></p><h1>🏦 UMN Bank</h1>
<p class="muted">Contul este legat de sesiunea Owner Minecraft Hosting și de verificarea 2FA. Acesta este un mediu financiar simulat, cu registru persistent.</p>
<div class="grid"><div class="metric"><span class="muted">Cont UMN</span><div class="big" id="account">—</div></div><div class="metric"><span class="muted">Sold de test</span><div class="big" id="balance">—</div></div><div class="metric"><span class="muted">Licență</span><div class="big" id="license">—</div></div></div>
<section class="panel"><h2>Cont și carduri</h2><button onclick="act('/api/bank/demo-credit')">Adaugă credit de test · 1.000 RON (o singură dată)</button><button onclick="issue('VISA')">Emite Visa de test</button><button onclick="issue('MASTERCARD')">Emite Mastercard de test</button><div id="newcard"></div><div id="cards"></div></section>
<section class="panel"><h2>Licență UMN Full</h2><p>10,00 RON din soldul demonstrativ · valabilitate 30 de zile · factură internă de test.</p><button onclick="act('/api/bank/license/checkout')">Plătește licența de test</button><div id="invoice"></div></section>
<section class="panel"><h2>Istoric tranzacții</h2><div id="ledger"></div></section>
<p id="notice"></p><p class="warn">IMPORTANT: numerele Visa/Mastercard afișate aici sunt numere publice de test, nu carduri emise de rețele. Nu există CVV, PIN, fonduri reale sau acceptare în afara UMN.</p>
</main><script>
const csrf={{ csrf|tojson }};
async function request(path,data=null){const o={method:data===null?'GET':'POST',headers:{'X-CSRF-Token':csrf,'Content-Type':'application/json'}};if(data!==null)o.body=JSON.stringify(data);const r=await fetch(path,o);const d=await r.json();if(!r.ok||d.ok===false)throw Error(d.error||'Operațiunea a eșuat');return d}
async function load(){try{const d=await request('/api/bank/overview');document.getElementById('account').textContent=d.account.id;document.getElementById('balance').textContent=(d.account.balance_minor/100).toLocaleString('ro-RO',{minimumFractionDigits:2})+' RON';document.getElementById('license').textContent=d.license&&d.license.status==='ACTIVE'&&d.license.expires>Date.now()/1000?'Activă până la '+new Date(d.license.expires*1000).toLocaleDateString('ro-RO'):'Inactivă';document.getElementById('cards').innerHTML=d.cards.length?d.cards.map(c=>'<div class="item">'+c.network+' •••• '+c.last4+' · '+c.status+' <button class="secondary" onclick="blockCard(\''+c.card_id+'\')">Blochează</button></div>').join(''):'Nu ai carduri.';document.getElementById('ledger').innerHTML=d.transactions.length?d.transactions.map(t=>'<div class="item">'+t.kind+' · '+(t.amount_minor/100).toFixed(2)+' RON · '+t.reference+'</div>').join(''):'Nicio tranzacție.';}catch(e){note(e.message)}}
function note(s){document.getElementById('notice').textContent=s}
async function act(path){try{const d=await request(path,{});note(d.message||'Operațiune reușită.');if(d.invoice)document.getElementById('invoice').textContent='Factură: '+d.invoice+' · adresă temporară: '+d.test_address;await load()}catch(e){note(e.message)}}
async function issue(network){try{const d=await request('/api/bank/cards',{network});document.getElementById('newcard').textContent=d.card.network+' · '+d.card.number+' · TEST ONLY';note(d.card.notice);await load()}catch(e){note(e.message)}}
async function blockCard(id){try{await request('/api/bank/cards/block',{card_id:id});note('Card blocat.');await load()}catch(e){note(e.message)}}
load();
</script></body></html>'''
    return Response(render_template_string(page, csrf=session.get("csrf", "")),
                    mimetype="text/html; charset=utf-8",
                    headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})
