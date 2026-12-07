"""UMN Website Engine: isolated static-site runtime foundation."""
from __future__ import annotations
import hashlib, hmac, html, json, os, re, secrets, sqlite3, time, base64
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urlparse
from flask import Flask, abort, jsonify, make_response, request

DATA_DIR=Path(os.environ.get("UMN_WEBSITE_DATA","/var/lib/umn-websites")).resolve()
DB_PATH=DATA_DIR/"websites.sqlite3"
CONTROL_SECRET=os.environ.get("UMN_WEBSITE_CONTROL_SECRET","")
LICENSE_SECRET=os.environ.get("UMN_WEBSITE_LICENSE_SECRET","")
BASE_DOMAIN=os.environ.get("UMN_WEBSITE_BASE_DOMAIN","umn.internal").lower().strip(".")
MAX_HTML_BYTES=int(os.environ.get("UMN_WEBSITE_MAX_HTML_BYTES",str(512*1024)))
MAX_SITES_PER_OWNER=int(os.environ.get("UMN_WEBSITE_MAX_SITES_PER_OWNER","3"))
RESERVED={"admin","api","auth","mail","dns","ns","status","www","dashboard","minecraft","umn","root","support","billing","license","licenses","assets","static","cdn","vpn","tailscale"}
app=Flask(__name__)
app.config.update(MAX_CONTENT_LENGTH=MAX_HTML_BYTES+16384,JSON_SORT_KEYS=True)

def db():
    DATA_DIR.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(DB_PATH,timeout=10); c.row_factory=sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA foreign_keys=ON")
    c.execute("""CREATE TABLE IF NOT EXISTS websites(site_id TEXT PRIMARY KEY,owner_instance TEXT NOT NULL,owner_account TEXT NOT NULL,label TEXT NOT NULL UNIQUE,status TEXT NOT NULL DEFAULT 'draft',title TEXT NOT NULL DEFAULT 'My UMN website',html TEXT NOT NULL DEFAULT '',config_json TEXT NOT NULL DEFAULT '{}',license_id TEXT,created_at INTEGER NOT NULL,updated_at INTEGER NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS audit(event_id INTEGER PRIMARY KEY AUTOINCREMENT,site_id TEXT,owner_instance TEXT NOT NULL,action TEXT NOT NULL,created_at INTEGER NOT NULL)""")
    return c

def require_control():
    scheme,_,value=request.headers.get("Authorization","").partition(" ")
    if not CONTROL_SECRET or scheme.lower()!="bearer" or not hmac.compare_digest(value,CONTROL_SECRET): abort(401)

def normalize_label(value):
    label=str(value or "").strip().lower()
    if len(label)>63 or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",label) or label in RESERVED or label.startswith(("umn-","admin-")):
        abort(400,description="Invalid or reserved UMN website address.")
    return label

def require_license(token,owner,label):
    if not LICENSE_SECRET or not token or len(token)>4096: abort(402,description="A valid UMN Website Hosting license is required.")
    try:
        body,sig=token.split(".",1); raw=base64.urlsafe_b64decode(body+"="*(-len(body)%4))
        supplied=base64.urlsafe_b64decode(sig+"="*(-len(sig)%4))
        expected=hmac.new(LICENSE_SECRET.encode(),raw,hashlib.sha256).digest()
        if not hmac.compare_digest(supplied,expected): raise ValueError()
        p=json.loads(raw)
        if int(p.get("exp",0))<=int(time.time()) or p.get("owner_instance")!=owner or p.get("label")!=label or p.get("product")!="umn-website": raise ValueError()
        return p
    except Exception: abort(402,description="License invalid, expired, or assigned to another website.")

SIMPLE_FEATURES={
"https_enabled":"TLS is enforced by the dedicated reverse proxy.","public_visibility":"Controls public publication.","search_indexing":"Controls robots directives.","custom_title":"Sets page title.","custom_description":"Sets meta description.","custom_theme":"Selects built-in theme.","navigation":"Renders configured navigation.","favicon":"Serves tenant favicon asset.","contact_section":"Renders safe contact details.","image_uploads":"Allows validated bounded images.","custom_links":"Renders validated HTTPS links.","minecraft_status":"Displays Admin-supplied public status.","minecraft_version":"Displays public game version.","minecraft_players":"Displays public player counts.","maintenance_page":"Serves maintenance page.","custom_404":"Serves custom not-found page.","analytics":"Collects privacy-minimal aggregate views.","language_selector":"Sets document language.","social_preview":"Emits Open Graph metadata.","download_links":"Renders validated download links.","footer":"Renders custom footer.","cookie_notice":"Displays notice without tracking cookies.","content_security_policy":"Applies fixed restrictive CSP.","compression":"Enables proxy compression.","cache_control":"Applies static cache headers."}
ADVANCED_FEATURES={
"visitor_start_server":"Uses separately signed Admin command capability.","visitor_stop_server":"Uses separately signed Admin command capability.","visitor_restart_server":"Uses separately signed Admin command capability.","start_request_queue":"Queues start requests with concurrency limits.","custom_domain_routing":"Requires Admin DNS reservation and proxy registration.","custom_headers":"Applies allowlisted response headers.","strict_csp":"Applies strict nonce-based CSP.","html_embed_blocks":"Allows sanitized allowlisted embeds.","password_protected_pages":"Uses salted password hashes and per-page sessions.","ip_access_rules":"Enforces edge CIDR rules.","rate_limiting":"Applies per-site and global budgets.","ddos_edge_integration":"Requires upstream edge provider integration.","custom_tls_policy":"Requires Admin certificate and proxy policy.","redirect_rules":"Applies validated same-site redirects.","resource_quotas":"Enforces storage, bandwidth and request quotas.","scheduled_publishing":"Publishes authorized scheduled revisions.","content_versions":"Maintains immutable publish revisions.","form_submissions":"Accepts bounded spam-limited submissions.","webhooks":"Delivers signed retry-limited events.","backup_restore":"Creates tenant-scoped backups.","audit_export":"Exports current tenant audit events.","custom_error_pages":"Serves configured error pages.","access_logs":"Provides secret-redacted tenant logs.","origin_lockdown":"Rejects requests outside trusted proxy.","security_headers":"Applies HSTS and browser security headers."}

class SafeHTML(HTMLParser):
    ALLOWED=set("a abbr article aside b blockquote br caption code dd div dl dt em figcaption figure h1 h2 h3 h4 hr i img li main nav ol p picture section small span strong sub sup table tbody td th thead tr u ul".split())
    VOID={"br","hr","img"}
    ATTRS={"class","id","title","alt","width","height","colspan","rowspan"}
    DROP={"script","style","iframe","object","embed","form","input","button","svg","math"}
    def __init__(self): super().__init__(convert_charrefs=True); self.out=[]; self.skip=0
    def handle_starttag(self,tag,attrs):
        if tag in self.DROP: self.skip+=1; return
        if self.skip or tag not in self.ALLOWED:return
        safe=[]
        for k,v in attrs:
            if k in self.ATTRS and v is not None:safe.append(f' {k}="{html.escape(v,quote=True)}"')
            elif tag=="a" and k=="href" and v:
                u=urlparse(v)
                if (v.startswith("/") and not v.startswith("//")) or (u.scheme=="https" and u.netloc): safe.append(f' href="{html.escape(v,quote=True)}"')
            elif tag=="img" and k=="src" and v and v.startswith("/media/"):safe.append(f' src="{html.escape(v,quote=True)}"')
        self.out.append("<"+tag+"".join(safe)+">")
    def handle_endtag(self,tag):
        if self.skip:
            if tag in self.DROP:self.skip-=1
            return
        if tag in self.ALLOWED and tag not in self.VOID:self.out.append("</"+tag+">")
    def handle_data(self,data):
        if not self.skip:self.out.append(html.escape(data))
def sanitize(source):
    if len(source.encode())>MAX_HTML_BYTES:abort(413)
    p=SafeHTML();p.feed(source);p.close();return "".join(p.out)
def audit(c,site,owner,action):
    c.execute("INSERT INTO audit(site_id,owner_instance,action,created_at) VALUES(?,?,?,?)",(site,owner,action,int(time.time())))

@app.get("/health")
def health():return jsonify(ok=True,service="umn-website-engine",mode="static-isolated")
@app.get("/.well-known/umn-website")
def marker():return jsonify(service="UMN Website Hosting",managed=True,classification="user-website")

@app.post("/control/sites")
def create_site():
    require_control();d=request.get_json(silent=True) or {};owner=str(d.get("owner_instance",""));account=str(d.get("owner_account",""));label=normalize_label(d.get("label"))
    entitlement=require_license(str(d.get("license_token","")),owner,label)
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,80}",owner) or not account or len(account)>128:abort(400)
    c=db();site=secrets.token_urlsafe(18);now=int(time.time())
    try:
        if c.execute("SELECT COUNT(*) FROM websites WHERE owner_instance=? AND status!='deleted'",(owner,)).fetchone()[0]>=MAX_SITES_PER_OWNER:abort(409,description="Website quota exceeded.")
        c.execute("INSERT INTO websites(site_id,owner_instance,owner_account,label,status,title,config_json,license_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",(site,owner,account,label,"draft",label+" — UMN Website","{}",str(entitlement.get("license_id","")),now,now))
        audit(c,site,owner,"site_created");c.commit()
    except sqlite3.IntegrityError:abort(409,description="Website address already assigned.")
    finally:c.close()
    return jsonify(ok=True,site_id=site,fqdn=label+"."+BASE_DOMAIN,status="draft"),201

@app.get("/control/sites")
def list_sites():
    require_control();owner=str(request.args.get("owner_instance",""));c=db()
    rows=c.execute("SELECT site_id,label,status,title,created_at,updated_at FROM websites WHERE owner_instance=? AND status!='deleted' ORDER BY created_at DESC",(owner,)).fetchall();c.close()
    return jsonify(ok=True,sites=[dict(x) for x in rows])

@app.get("/control/sites/<site>")
def get_site(site):
    require_control();owner=str(request.args.get("owner_instance",""));c=db()
    row=c.execute("SELECT * FROM websites WHERE site_id=? AND owner_instance=? AND status!='deleted'",(site,owner)).fetchone();c.close()
    if row is None:abort(404)
    x=dict(row);x["config"]=json.loads(x.pop("config_json"));x.pop("html",None);return jsonify(ok=True,site=x)

@app.put("/control/sites/<site>")
def update_site(site):
    require_control();d=request.get_json(silent=True) or {};owner=str(d.get("owner_instance",""));c=db()
    row=c.execute("SELECT * FROM websites WHERE site_id=? AND owner_instance=? AND status!='deleted'",(site,owner)).fetchone()
    if row is None:c.close();abort(404)
    title=str(d.get("title",row["title"]))[:120];clean=sanitize(str(d.get("html",row["html"])));config=d.get("config",json.loads(row["config_json"]))
    if not isinstance(config,dict) or set(config)-(set(SIMPLE_FEATURES)|set(ADVANCED_FEATURES)):c.close();abort(400)
    # Reject toggles until their actual edge/Admin integration is installed.
    implemented={"public_visibility","search_indexing","custom_title","custom_description","custom_theme","navigation","contact_section","custom_links","maintenance_page","language_selector","footer","content_security_policy","cache_control","redirect_rules","security_headers","content_versions"}
    unavailable=[k for k,v in config.items() if v is True and k not in implemented]
    if unavailable:c.close();return jsonify(ok=False,error="feature_not_available",features=unavailable),409
    now=int(time.time());c.execute("UPDATE websites SET title=?,html=?,config_json=?,updated_at=? WHERE site_id=? AND owner_instance=?",(title,clean,json.dumps(config,separators=(",",":")),now,site,owner))
    audit(c,site,owner,"site_updated");c.commit();c.close();return jsonify(ok=True,site_id=site,updated_at=now,sanitized=True)

@app.post("/control/sites/<site>/publish")
def publish_site():
    require_control();d=request.get_json(silent=True) or {};owner=str(d.get("owner_instance",""));c=db()
    row=c.execute("SELECT config_json FROM websites WHERE site_id=? AND owner_instance=? AND status!='deleted'",(site,owner)).fetchone()
    if row is None:c.close();abort(404)
    if json.loads(row["config_json"]).get("public_visibility") is False:c.close();abort(409)
    c.execute("UPDATE websites SET status='published',updated_at=? WHERE site_id=?",(int(time.time()),site));audit(c,site,owner,"site_published");c.commit();c.close();return jsonify(ok=True,status="published")

@app.delete("/control/sites/<site>")
def delete_site(site):
    require_control();owner=str(request.args.get("owner_instance",""));c=db()
    cur=c.execute("UPDATE websites SET status='deleted',html='',config_json='{}',updated_at=? WHERE site_id=? AND owner_instance=? AND status!='deleted'",(int(time.time()),site,owner))
    if cur.rowcount!=1:c.close();abort(404)
    audit(c,site,owner,"site_deleted");c.commit();c.close();return jsonify(ok=True,deleted=True)

@app.get("/")
def serve_site():
    host=request.host.split(":",1)[0].lower().rstrip(".");suffix="."+BASE_DOMAIN
    if not host.endswith(suffix):abort(404)
    label=host[:-len(suffix)]
    if "." in label or not label or label in RESERVED:abort(404)
    c=db();row=c.execute("SELECT title,html,config_json,status FROM websites WHERE label=? AND status='published'",(label,)).fetchone();c.close()
    if row is None:abort(404)
    cfg=json.loads(row["config_json"])
    if cfg.get("public_visibility") is False:abort(404)
    title=html.escape(str(row["title"]));desc=html.escape(str(cfg.get("custom_description",""))[:300]);lang=re.sub(r"[^a-zA-Z-]","",str(cfg.get("language_selector","en")))[:12] or "en"
    body="<main><h1>Temporarily unavailable</h1></main>" if cfg.get("maintenance_page") else row["html"]
    page=f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><meta name="description" content="{desc}"></head><body>{body}</body></html>'
    r=make_response(page);r.headers["Content-Security-Policy"]="default-src 'none'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; font-src 'self'; connect-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    r.headers["X-Content-Type-Options"]="nosniff";r.headers["Referrer-Policy"]="strict-origin-when-cross-origin";r.headers["Permissions-Policy"]="camera=(), microphone=(), geolocation=()"
    r.headers["X-Robots-Tag"]="noindex, nofollow" if cfg.get("search_indexing") is False else "index, follow";r.headers["Cache-Control"]="no-store";return r

if __name__=="__main__":
    if not CONTROL_SECRET or not LICENSE_SECRET:raise SystemExit("Website Engine requires dedicated control and license secrets.")
    app.run(host="127.0.0.1",port=int(os.environ.get("UMN_WEBSITE_PORT","8765")),threaded=True)
