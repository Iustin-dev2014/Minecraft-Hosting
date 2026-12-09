"""UMN Help assistant UI/API. AI keys are never stored or received here."""
import html
import ipaddress
import json
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlparse

import requests
from flask import Blueprint, Response, jsonify, redirect, request, session

_PENDING_TTL = 180
_PAGE = r"""<!doctype html>
<html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark"><title>Need Help? · UMN</title>
<style>
:root{color-scheme:dark;--bg:#08111f;--panel:#111f33;--line:#29415f;--text:#edf5ff;--muted:#9bb0c9;--cyan:#5be3f4;--green:#57e6a4;--red:#ff7f91}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 15% 0,#1b3d61 0,transparent 42%),var(--bg);color:var(--text);font:15px system-ui;min-height:100vh}
main{width:min(980px,94vw);margin:28px auto;padding:16px}.top{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
h1{font-size:clamp(26px,5vw,38px);margin:8px 0}.sub{color:var(--muted);line-height:1.55}.panel{background:#101f33ed;border:1px solid var(--line);border-radius:18px;padding:18px;margin:16px 0;box-shadow:0 18px 55px #0005}
#chat{height:min(56vh,620px);overflow:auto;display:flex;flex-direction:column;gap:12px;padding:4px}
.msg{max-width:88%;white-space:pre-wrap;overflow-wrap:anywhere;padding:13px 15px;border-radius:14px;line-height:1.5}
.user{align-self:flex-end;background:#164a66}.assistant{align-self:flex-start;background:#1a2c44;border:1px solid #2a4260}
.composer{display:flex;gap:10px;align-items:stretch}.composer textarea{flex:1;min-width:0;min-height:64px;resize:vertical;background:#081526;color:var(--text);border:1px solid #34516e;border-radius:12px;padding:12px;font:inherit}
button{border:0;border-radius:11px;padding:11px 16px;font:600 14px system-ui;cursor:pointer;background:#247ac0;color:white}button:disabled{opacity:.5;cursor:wait}.secondary{background:#263b55}.allow{background:#13875e}.deny{background:#7c3346}
.action{border:1px solid #9a7a36;background:#2c281b;border-radius:14px;padding:14px;margin:8px 0}.action p{color:#f3d89b}
.status{min-height:22px;color:var(--muted);margin-top:8px}.pill{border:1px solid #3c5976;border-radius:999px;padding:5px 10px;color:#b8d5ef;font-size:12px}
a{color:var(--cyan)}@media(max-width:600px){main{padding:8px}.panel{padding:12px}.composer{flex-direction:column}.msg{max-width:96%}}
</style></head><body><main>
<div class="top"><div><div class="pill">UMN · SMART ASSISTANT</div><h1>✨ Need Help?</h1><p class="sub">Întreabă orice despre Minecraft Hosting și DASHBIRD Admin. Asistentul poate propune operațiuni, dar nu modifică nimic fără aprobarea ta explicită.</p></div><button class="secondary" onclick="location.href='/'">← Dashboard</button></div>
<section class="panel"><div id="chat" aria-live="polite"><div class="msg assistant">Salut! 😊 Sunt asistentul UMN. Te pot ajuta cu serverul, configurarea, modurile și funcțiile disponibile. Spune-mi ce vrei să faci!</div></div>
<div class="composer"><textarea id="prompt" maxlength="8000" placeholder="Scrie întrebarea ta..."></textarea><button id="send" onclick="sendMessage()">Trimite ↗</button></div><div id="status" class="status" role="status"></div>
<p class="sub" style="font-size:12px">Datele trimise furnizorului AI includ doar mesajele conversației și contextul tehnic minim al instanței. Cheile, parolele, tokenurile și secretele Admin nu sunt transmise.</p>
</section></main>
<script>
const csrf={{ csrf|tojson }};
const history=[];
const chat=document.getElementById('chat'),statusEl=document.getElementById('status'),send=document.getElementById('send'),promptEl=document.getElementById('prompt');
function bubble(text,who){const el=document.createElement('div');el.className='msg '+who;el.textContent=text;chat.appendChild(el);chat.scrollTop=chat.scrollHeight;return el}
async function openHelp(){try{const r=await fetch('/api/help/dashboard-url');const d=await r.json();if(r.ok&&d.dashboard_url){const target=new URL('/help',d.dashboard_url);location.assign(target.href);return}}catch(e){}location.assign('/help')}
function actionCard(action,token){const box=document.createElement('div');box.className='action';const title=document.createElement('strong');title.textContent='⚠️ Confirmare necesară';box.appendChild(title);const p=document.createElement('p');const names={server_start:'Pornire server Minecraft',server_stop:'Oprire server Minecraft',server_restart:'Repornire server Minecraft',server_install:'Instalare / schimbare software Minecraft',backup_create:'Creare backup Minecraft',backup_restore:'Restaurare backup Minecraft',mod_install:'Instalare mod sau plugin',account_user_create:'Creare utilizator în cont',player_action:'Acțiune asupra unui jucător',file_save:'Modificare fișier Minecraft',send_email:'Trimitere e-mail din UMN Mail'};p.textContent=names[action.name]||'Operațiune pe server';box.appendChild(p);if(action.name==='server_install'){const detail=document.createElement('div');detail.textContent='Minecraft '+action.args.minecraft+' · '+action.args.software+(action.args.loader?' · '+action.args.loader:'');box.appendChild(detail)}else if(action.name==='mod_install'){const detail=document.createElement('div');detail.textContent=(action.args.project_title||action.args.type)+' · '+(action.args.version_number||('release '+action.args.version_id))+' · Minecraft '+(action.args.minecraft_version||'')+' · '+(action.args.loader||'');box.appendChild(detail)}else if(action.name==='backup_restore'){const detail=document.createElement('div');detail.textContent=action.args.name;box.appendChild(detail)}else if(action.name==='account_user_create'){const detail=document.createElement('div');detail.textContent=action.args.username+' · '+action.args.role;box.appendChild(detail)}else if(action.name==='player_action'){const detail=document.createElement('div');detail.textContent=action.args.action+' · '+action.args.name;box.appendChild(detail)}else if(action.name==='file_save'){const detail=document.createElement('pre');detail.style.cssText='white-space:pre-wrap;overflow-wrap:anywhere;max-height:260px;overflow:auto;background:#081526;padding:10px;border-radius:8px';detail.textContent=action.args.path+'\n'+String(action.args.content||'');box.appendChild(detail)}else if(action.name==='send_email'){const detail=document.createElement('pre');detail.style.cssText='white-space:pre-wrap;overflow-wrap:anywhere;max-height:260px;overflow:auto;background:#081526;padding:10px;border-radius:8px';detail.textContent='Către: '+action.args.to+'\nSubiect: '+action.args.subject+'\n\n'+String(action.args.body||'');box.appendChild(detail)}
const row=document.createElement('div');row.style.cssText='display:flex;gap:8px;margin-top:12px;flex-wrap:wrap';const yes=document.createElement('button');yes.className='allow';yes.textContent='Allow · Execută';const no=document.createElement('button');no.className='deny';no.textContent='Refuză';row.append(yes,no);box.appendChild(row);yes.onclick=async()=>{yes.disabled=no.disabled=true;statusEl.textContent='Execut operațiunea aprobată…';try{const r=await fetch('/api/help/approve',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify({token})});const d=await r.json();if(!r.ok||!d.ok)throw Error(d.error||'Operațiunea a eșuat');bubble('✅ '+(d.message||'Operațiunea aprobată a fost executată.'),'assistant');statusEl.textContent='Gata!';}catch(e){bubble('Nu am putut executa operațiunea: '+e.message,'assistant');statusEl.textContent='';}box.remove()};no.onclick=async()=>{yes.disabled=no.disabled=true;try{await fetch('/api/help/deny',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify({token})})}catch(e){}box.remove();statusEl.textContent='Operațiunea a fost refuzată.'};chat.appendChild(box);chat.scrollTop=chat.scrollHeight}
async function sendMessage(){const text=promptEl.value.trim();if(!text||send.disabled)return;promptEl.value='';bubble(text,'user');history.push({role:'user',content:text});send.disabled=true;statusEl.textContent='Asistentul se gândește…';try{const r=await fetch('/api/help/chat',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify({messages:history.slice(-12)})});const d=await r.json();if(!r.ok||!d.ok)throw Error(d.error||'Serviciul AI nu este disponibil');const reply=d.reply||'Am primit răspunsul.';bubble(reply,'assistant');history.push({role:'assistant',content:reply});if(d.action&&d.approval_token)actionCard(d.action,d.approval_token);statusEl.textContent='';}catch(e){bubble('Nu am putut obține răspunsul: '+e.message,'assistant');statusEl.textContent='';}finally{send.disabled=false;promptEl.focus()}}
promptEl.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();sendMessage()}})
</script></body></html>"""

def _role_allows_action(role, action_name):
    permissions = {
        "Owner": {"server_start","server_stop","server_restart","server_install","backup_create","backup_restore","mod_install","account_user_create","player_action","file_save","send_email"},
        "Admin": {"server_start","server_stop","server_restart","server_install","backup_create","mod_install","player_action","file_save"},
        "Moderator": {"player_action"},
    }
    return action_name in permissions.get(str(role or ""), set())


def register_help_assistant(app, context_provider):
    bp = Blueprint("umn_help_assistant_" + secrets.token_hex(4), __name__)

    def _local_get(path, query=None):
        serializer=app.session_interface.get_signing_serializer(app)
        cookie=serializer.dumps(dict(session))
        with app.test_client() as client:
            client.set_cookie(app.config.get("SESSION_COOKIE_NAME","session"),cookie)
            response=client.get(path,query_string=query or {})
            data=response.get_json(silent=True) or {}
            if response.status_code>=400:
                raise RuntimeError(str(data.get("error") or "Nu am putut verifica datele Modrinth."))
            return data
    @bp.get("/api/help/dashboard-url")
    def help_dashboard_url():
        if not session.get("username"):
            return jsonify(ok=False,error="Login required"),401
        context=context_provider() or {}
        target=str(context.get("dashboard_url") or "").strip()
        if target and "://" not in target:
            target="https://"+target
        parsed=urlparse(target)
        if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password:
            return jsonify(ok=False,error="Adresa Dashboard Owner nu este configurată."),503
        return jsonify(ok=True,dashboard_url=target)

    @bp.get("/help")
    def help_page():
        if not session.get("username"):
            return redirect("/?next=%2Fhelp")
        from flask import render_template_string
        return render_template_string(_PAGE, csrf=session.get("csrf", ""))

    @bp.post("/api/help/chat")
    def help_chat():
        if not session.get("username"):
            return jsonify(ok=False, error="Login required"), 401
        payload = request.get_json(silent=True) or {}
        messages = payload.get("messages")
        if not isinstance(messages, list) or not messages or len(messages) > 12:
            return jsonify(ok=False, error="Conversație invalidă."), 400
        clean=[]
        for item in messages:
            if not isinstance(item, dict) or item.get("role") not in {"user","assistant"}:
                return jsonify(ok=False,error="Mesaj invalid."),400
            value=item.get("content")
            if not isinstance(value,str) or not value.strip() or len(value)>8000:
                return jsonify(ok=False,error="Mesaj invalid sau prea lung."),400
            clean.append({"role":item["role"],"content":value})
        instance_id=str(os.environ.get("UMN_INSTANCE_ID","")).strip()
        admin_ip=str(os.environ.get("UMN_ADMIN_TAILSCALE_IP","")).strip()
        if not instance_id or not admin_ip:
            return jsonify(ok=False,error="Identitatea privată a instanței UMN nu este disponibilă."),503
        try:
            context=context_provider() or {}
            context={k:v for k,v in context.items() if k not in {"password","token","secret","api_key","cookie"}}
            ca=Path("runtime/umn-root-ca.crt")
            verify=str(ca) if ca.is_file() else True
            admin_address=ipaddress.ip_address(admin_ip)
            if admin_address not in ipaddress.ip_network("100.64.0.0/10"):
                return jsonify(ok=False,error="Adresa privată Admin nu este validă."),503
            response=requests.post(
                "http://"+str(admin_address)+":8787/api/v1/ai/chat/"+instance_id,
                json={"messages":clean,"context":context},
                headers={"Accept":"application/json"},
                timeout=(8,125))
            try:data=response.json()
            except Exception:raise RuntimeError("Admin AI gateway returned an invalid response (HTTP "+str(response.status_code)+").")
            if not response.ok or data.get("ok") is not True:
                raise RuntimeError(str(data.get("error") or ("Admin AI gateway HTTP "+str(response.status_code))))
            action=data.get("action")
            result={"ok":True,"reply":str(data.get("reply") or "")[:6000],"action":None}
            if isinstance(action,dict) and action.get("name")=="mod_install" and isinstance(action.get("args"),dict) and action["args"].get("query"):
                kind=str(action["args"].get("type") or "mods")
                query=str(action["args"].get("query") or "")[:120]
                if kind not in {"mods","plugins"} or len(query)<2:
                    return jsonify(ok=False,error="Căutarea modului/pluginului este invalidă."),400
                search=_local_get("/api/addons/search",{"type":kind,"q":query})
                hits=search.get("results") or []
                if not hits:
                    return jsonify(ok=True,reply="Nu am găsit un rezultat Modrinth pentru „"+query+"”. Încearcă un nume mai exact.",action=None)
                selected_project=hits[0]
                project_id=str(selected_project.get("project_id") or "")
                if not __import__("re").fullmatch(r"[A-Za-z0-9]{6,64}",project_id):
                    return jsonify(ok=False,error="Modrinth a returnat un identificator de proiect invalid."),502
                details=_local_get("/api/addons/project/"+project_id)
                compatible=details.get("compatible_versions") or []
                if not compatible:
                    return jsonify(ok=True,reply="Am găsit „"+str(selected_project.get("title") or query)+"”, dar nu există o versiune compatibilă cu Minecraft "+str(details.get("minecraft_version") or "?")+" și loaderul "+str(details.get("loader") or "?")+". Nu am instalat nimic.",action=None)
                release=compatible[0]
                action={"name":"mod_install","args":{"type":kind,"version_id":str(release.get("id") or ""),"project_title":str(selected_project.get("title") or query)[:120],"version_number":str(release.get("version_number") or release.get("name") or "")[:80],"minecraft_version":str(details.get("minecraft_version") or "")[:40],"loader":str(details.get("loader") or "")[:40]}}
            if isinstance(action,dict) and action.get("name") in {"server_start","server_stop","server_restart","server_install","backup_create","backup_restore","mod_install","account_user_create","player_action","file_save","send_email"}:
                account_context=(context_provider() or {}).get("account",{})
                if not _role_allows_action(account_context.get("role"),action.get("name")):
                    result["reply"] += "\nRolul contului tău nu permite această operațiune; nu am pregătit nicio modificare."
                    action=None
            if isinstance(action,dict) and action.get("name") in {"server_start","server_stop","server_restart","server_install","backup_create","backup_restore","mod_install","account_user_create","player_action","file_save","send_email"}:
                token=secrets.token_urlsafe(32)
                session["umn_help_pending_action"]={"token":token,"action":action,"created":int(time.time()),"user":session.get("username")}
                result["action"]=action
                result["approval_token"]=token
            return jsonify(result)
        except requests.Timeout:
            return jsonify(ok=False,error="Admin AI gateway nu a răspuns la timp. Încearcă din nou."),504
        except Exception as exc:
            return jsonify(ok=False,error=str(exc)[:600]),502

    def _pending(payload):
        pending=session.get("umn_help_pending_action")
        token=str(payload.get("token",""))
        if not isinstance(pending,dict) or not token or not secrets.compare_digest(token,str(pending.get("token",""))):
            return None
        if int(time.time())-int(pending.get("created",0))>_PENDING_TTL or pending.get("user")!=session.get("username"):
            session.pop("umn_help_pending_action",None)
            return None
        return pending

    @bp.post("/api/help/deny")
    def help_deny():
        if not session.get("username"):return jsonify(ok=False,error="Login required"),401
        pending=_pending(request.get_json(silent=True) or {})
        if not pending:return jsonify(ok=False,error="Confirmarea a expirat sau nu este validă."),409
        session.pop("umn_help_pending_action",None)
        return jsonify(ok=True,denied=True)

    @bp.post("/api/help/approve")
    def help_approve():
        if not session.get("username"):return jsonify(ok=False,error="Login required"),401
        pending=_pending(request.get_json(silent=True) or {})
        if not pending:return jsonify(ok=False,error="Confirmarea a expirat sau nu este validă."),409
        action=pending.get("action",{})
        name=action.get("name")
        args=action.get("args",{}) if isinstance(action.get("args"),dict) else {}
        if name=="send_email":
            if str((context_provider() or {}).get("account", {}).get("role") or "")!="Owner":
                session.pop("umn_help_pending_action",None)
                return jsonify(ok=False,error="Trimiterea e-mailurilor în numele Owner-ului este disponibilă numai Owner-ului."),403
            instance_id=str(os.environ.get("UMN_INSTANCE_ID","")).strip()
            ca=Path("runtime/umn-root-ca.crt")
            try:
                admin_address=ipaddress.ip_address(str(os.environ.get("UMN_ADMIN_TAILSCALE_IP","")).strip())
                if admin_address not in ipaddress.ip_network("100.64.0.0/10"):
                    raise RuntimeError("Adresa privată Admin nu este validă.")
                response=requests.post("http://"+str(admin_address)+":8787/api/v1/ai/mail/"+instance_id,
                    json=args,headers={"Accept":"application/json"},timeout=(8,35))
                result=response.json()
                if not response.ok or result.get("ok") is not True:
                    raise RuntimeError(str(result.get("error") or "UMN Mail nu a acceptat mesajul."))
                session.pop("umn_help_pending_action",None)
                return jsonify(ok=True,message="✉️ Mesajul a fost acceptat de UMN Mail pentru livrare către "+", ".join(result.get("recipients",[]))+".")
            except Exception as exc:
                session.pop("umn_help_pending_action",None)
                return jsonify(ok=False,error=str(exc)[:500]),502
        routes={
            "server_start":("/api/start",{}),
            "server_stop":("/api/stop",{}),
            "server_restart":("/api/restart",{}),
            "server_install":("/api/install",args),
            "backup_create":("/api/backups/create",{}),
            "backup_restore":("/api/backups/restore",args),
            "mod_install":("/api/addons/install",args),
            "account_user_create":("/api/users",{"username":str(args.get("username","")),"password":secrets.token_urlsafe(24),"role":str(args.get("role","Moderator"))}),
            "player_action":("/api/player",args),
            "file_save":("/api/files/save",args),
        }
        if name not in routes:
            session.pop("umn_help_pending_action",None)
            return jsonify(ok=False,error="Acțiunea nu este permisă."),403
        path,data=routes[name]
        if name=="file_save":
            relative=Path(str(data.get("path","")))
            content=str(data.get("content",""))
            blocked={"runtime","database","backups",".git",".ssh","secrets","credentials"}
            if relative.is_absolute() or not relative.parts or any(part in {"..","."} or part.lower() in blocked or part.startswith(".") for part in relative.parts) or relative.suffix.lower() in {".key",".pem",".p12",".pfx",".env"}:
                session.pop("umn_help_pending_action",None)
                return jsonify(ok=False,error="Calea fișierului este protejată și nu poate fi modificată de asistent."),400
            if len(content)>100000 or __import__("re").search(r"(?i)(password|secret|token|api[_-]?key|private[_-]?key)\s*[=:]",content):
                session.pop("umn_help_pending_action",None)
                return jsonify(ok=False,error="Conținutul depășește limita sau pare să conțină secrete; modificarea a fost blocată."),400
        if name=="mod_install" and (data.get("type") not in {"mods","plugins"} or not __import__("re").fullmatch(r"[A-Za-z0-9]{6,64}",str(data.get("version_id","")))):
            session.pop("umn_help_pending_action",None)
            return jsonify(ok=False,error="Identificatorul versiunii Modrinth este invalid."),400
        if name=="account_user_create" and not __import__("re").fullmatch(r"[A-Za-z0-9_-]{3,24}",str(data.get("username",""))):
            session.pop("umn_help_pending_action",None)
            return jsonify(ok=False,error="Numele utilizatorului este invalid."),400
        # Re-enter the existing authenticated Flask route so its role checks,
        # MFA checks, validation and business logic remain authoritative.
        serializer=app.session_interface.get_signing_serializer(app)
        cookie=serializer.dumps(dict(session))
        csrf=session.get("csrf","")
        with app.test_client() as client:
            client.set_cookie(app.config.get("SESSION_COOKIE_NAME","session"),cookie)
            response=client.post(path,json=data,headers={"X-CSRF-Token":csrf})
            try:result=response.get_json()
            except Exception:result=None
            status=response.status_code
        session.pop("umn_help_pending_action",None)
        if status>=400 or not isinstance(result,dict) or result.get("ok") is False:
            return jsonify(ok=False,error=(result or {}).get("error") or (result or {}).get("message") or "Operațiunea a fost refuzată de dashboard."),status
        message=(result or {}).get("message") or "Operațiunea a fost executată."
        if name=="account_user_create":
            message="Utilizator creat: "+str(data.get("username"))+" · rol "+str(data.get("role"))+". Parola generată o singură dată: "+str(data.get("password"))
        elif name=="backup_create":
            message="Backup creat: "+str((result or {}).get("name") or "gata")
        elif name=="mod_install":
            message="Instalarea a fost pornită. Verifică progresul în fila Mods/Plugins."
        return jsonify(ok=True,message=message)
    app.register_blueprint(bp)
