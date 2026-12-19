import importlib.util
import pathlib
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch
from flask import Flask

ROOT = pathlib.Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("umn_help_assistant_test", ROOT / "scripts" / "umn_help_assistant.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class NeedHelpAssistantTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = "test-only-session-secret"
        MODULE.register_help_assistant(self.app, lambda: {"account": {"role": "Owner"}, "dashboard_url": "https://owner.umn.internal"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as state:
            state["username"] = "owner"
            state["csrf"] = "test-csrf"

    def test_help_page_requires_login(self):
        anonymous = self.app.test_client()
        response = anonymous.get("/help")
        self.assertEqual(response.status_code, 302)

    def test_help_page_renders_for_authenticated_user(self):
        response = self.client.get("/help")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Need Help?", response.data)

    def test_help_page_exposes_monthly_ai_usage_graphs_and_quota_request(self):
        response = self.client.get("/help")
        self.assertEqual(response.status_code, 200)
        for marker in (b'id="usagePanel"', b'id="usageMessages"', b'id="usageTokens"',
                       b'id="usageMinutes"', b'/api/help/ai/usage', b'Solicit'):
            self.assertIn(marker, response.data)

    def test_help_page_exposes_billing_and_usage_button(self):
        response = self.client.get("/help")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="billingButton"', response.data)
        self.assertIn(b'/api/help/ai/billing/open', response.data)

    def test_help_page_exposes_max_studio_only_after_max_entitlement_is_detected(self):
        response = self.client.get("/help")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="maxStudioButton"', response.data)
        self.assertIn(b"premium.plan", response.data)
        self.assertIn(b"/help/max-studio", response.data)

    def test_max_studio_page_renders_chat_vault_and_automation_tabs(self):
        response = self.client.get("/help/max-studio")
        self.assertEqual(response.status_code, 200)
        for marker in (b"UMN MAX Studio", b"Secret Chat", b"Memory Vault",
                       b"Automation Core", b"Qwen3-4B", b"Gemma 4 E2B",
                       b"toolPlus", b"Use Tool", b"tool_calls", b"toolSupport", b"supported_models"):
            self.assertIn(marker, response.data)

    def test_max_proxy_requires_login_and_csrf(self):
        anonymous = self.app.test_client()
        self.assertEqual(anonymous.get("/api/help/max/features").status_code, 401)
        response = self.client.post("/api/help/max/secret-chat/message", json={
            "model": "qwen3:4b", "messages": [{"role": "user", "content": "Salut"}]
        })
        self.assertEqual(response.status_code, 403)

    def test_max_secret_chat_proxy_forwards_selected_model_to_private_admin(self):
        class FakeResponse:
            ok = True
            status_code = 200
            def json(self):
                return {"ok": True, "reply": "Răspuns MAX", "provider": "gemma4:e2b"}
        with patch.dict(MODULE.os.environ, {
            "UMN_INSTANCE_ID": "umn-test-123",
            "UMN_ADMIN_TAILSCALE_IP": "100.64.0.10",
        }), patch.object(MODULE, "_ai_http_request", return_value=FakeResponse()) as admin_call:
            response = self.client.post("/api/help/max/secret-chat/message", json={
                "model": "gemma4:e2b",
                "messages": [{"role": "user", "content": "Salut"}],
            }, headers={"X-CSRF-Token": "test-csrf"})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["reply"], "Răspuns MAX")
        self.assertEqual(admin_call.call_args.args[0], "POST")
        self.assertIn("/api/v1/ai/max/secret-chat/umn-test-123/message", admin_call.call_args.args[1])
        self.assertEqual(admin_call.call_args.kwargs["json"]["model"], "gemma4:e2b")
        self.assertTrue(admin_call.call_args.kwargs["json"]["allow_colab_gpu"])

    def test_max_secret_chat_tools_endpoint_filters_catalog_by_session_role(self):
        class FakeResponse:
            ok = True
            status_code = 200
            def json(self):
                return {"ok": True, "tools": [
                    {"name": "server_status", "roles": ["Owner", "Admin"]},
                    {"name": "send_email", "roles": ["Owner"]},
                    {"name": "owner_only_secret", "roles": ["Owner"]},
                    {"name": "moderator_only", "roles": ["Moderator"]},
                ]}
        with patch.dict(MODULE.os.environ, {"UMN_INSTANCE_ID": "umn-test-123",
                                            "UMN_ADMIN_TAILSCALE_IP": "100.64.0.10"}), \
             patch.object(MODULE, "_ai_http_request", return_value=FakeResponse()) as admin_call:
            response = self.client.get("/api/help/max/secret-chat/tools")
        self.assertEqual(response.status_code, 200, response.get_json())
        names = {item["name"] for item in response.get_json()["tools"]}
        self.assertEqual(names, {"server_status", "send_email", "owner_only_secret"})
        self.assertIn("/api/v1/ai/max/secret-chat/umn-test-123/tools", admin_call.call_args.args[1])
    def test_secret_chat_validates_selected_tools_against_admin_registry(self):
        class FakeResponse:
            ok = True
            status_code = 200
            def __init__(self, data):
                self.data = data
            def json(self):
                return self.data
        registry = {"ok": True, "capabilities": {
            "schema_version": 1,
            "read_actions": [{"name": "server_status", "description": "Status",
                              "method": "GET", "path": "/api/status",
                              "roles": ["Owner"], "confirmation": False, "args": {}}],
            "write_actions": [],
        }}
        result = {"ok": True, "reply": "Serverul este online.", "provider": "qwen3:4b", "tool_calls": []}
        with patch.dict(MODULE.os.environ, {"UMN_INSTANCE_ID": "umn-test-123",
                                            "UMN_ADMIN_TAILSCALE_IP": "100.64.0.10"}), \
             patch.object(MODULE, "_ai_http_request",
                           side_effect=[FakeResponse(registry), FakeResponse(result)]) as admin_call:
            response = self.client.post("/api/help/max/secret-chat/message", json={
                "model": "qwen3:4b", "tools": ["server_status"],
                "messages": [{"role": "user", "content": "Verifică serverul"}],
            }, headers={"X-CSRF-Token": "test-csrf"})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(admin_call.call_count, 2)
        self.assertIn("/api/v1/ai/capabilities/umn-test-123", admin_call.call_args_list[0].args[1])
        self.assertEqual(admin_call.call_args_list[1].kwargs["json"]["tools"], ["server_status"])

    def test_ai_billing_handoff_requires_owner_and_returns_admin_page_url(self):
        class FakeResponse:
            ok = True
            status_code = 200
            def json(self):
                return {"ok": True, "url": "https://api.umn.internal/account/ai/billing-and-usage/token?handoff=one-use"}
        with patch.dict(MODULE.os.environ, {"UMN_INSTANCE_ID": "umn-test-123",
                                            "UMN_ADMIN_TAILSCALE_IP": "100.64.0.10"}), \
             patch.object(MODULE, "_ai_http_request", return_value=FakeResponse()):
            response = self.client.post("/api/help/ai/billing/open", json={},
                                        headers={"X-CSRF-Token": "test-csrf"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("/account/ai/billing-and-usage/token", response.get_json()["url"])

    def test_billing_handoff_syncs_local_premium_before_opening_billing_page(self):
        temp = tempfile.TemporaryDirectory()
        bank_root = pathlib.Path(temp.name)
        bank_path = bank_root / "bank.sqlite3"
        now = int(time.time())
        connection = sqlite3.connect(str(bank_path))
        connection.execute("""CREATE TABLE subscriptions(
            subscription_id TEXT PRIMARY KEY, owner TEXT NOT NULL, plan TEXT NOT NULL,
            card_id TEXT NOT NULL, status TEXT NOT NULL, amount_minor INTEGER NOT NULL,
            started_at INTEGER NOT NULL, period_start INTEGER NOT NULL, period_end INTEGER NOT NULL,
            next_charge_at INTEGER NOT NULL, carry_tokens INTEGER NOT NULL DEFAULT 0,
            carry_messages INTEGER NOT NULL DEFAULT 0, carry_processing INTEGER NOT NULL DEFAULT 0,
            allowance_tokens INTEGER NOT NULL DEFAULT 1000000,
            allowance_messages INTEGER NOT NULL DEFAULT 10000,
            allowance_processing INTEGER NOT NULL DEFAULT 600000,
            used_tokens INTEGER NOT NULL DEFAULT 0, used_messages INTEGER NOT NULL DEFAULT 0,
            used_processing INTEGER NOT NULL DEFAULT 0, last_charge_reference TEXT,
            cancel_requested_at INTEGER, billing_json TEXT NOT NULL DEFAULT '{}',
            quota_reset_at INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        )""")
        connection.execute(
            """INSERT INTO subscriptions(
               subscription_id,owner,plan,card_id,status,amount_minor,started_at,period_start,
               period_end,next_charge_at,carry_tokens,carry_messages,carry_processing,
               allowance_tokens,allowance_messages,allowance_processing,used_tokens,used_messages,
               used_processing,last_charge_reference,billing_json,quota_reset_at,created_at,updated_at
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("UMN-PREMIUM-" + "C" * 20, "owner", "annual", "UMN-CARD-" + "D" * 18,
             "ACTIVE", 69110, now, now, now + 365 * 86400, now + 365 * 86400,
             0, 0, 0, 1000000, 10000, 600000, 0, 0, 0, "test-ref", "{}", now + 30 * 86400, now, now),
        )
        connection.commit()
        connection.close()

        class FakeResponse:
            ok = True
            status_code = 200
            def __init__(self, data):
                self.data = data
            def json(self):
                return self.data

        calls = []
        def fake_request(method, url, **kwargs):
            calls.append((method, url, kwargs.get("json")))
            if url.endswith("/subscription/sync-website"):
                return FakeResponse({"ok": True, "active": True, "website_hosting_full": True})
            return FakeResponse({"ok": True, "url": "https://api.umn.internal/account/ai/billing-and-usage/token"})

        try:
            with patch.dict(MODULE.os.environ, {
                "UMN_INSTANCE_ID": "umn-test-123",
                "UMN_ACCOUNT_LOGIN": "owner",
                "UMN_ADMIN_TAILSCALE_IP": "100.64.0.10",
                "UMN_BANK_DATA": str(bank_root),
            }), patch.object(MODULE, "_ai_http_request", side_effect=fake_request):
                response = self.client.post("/api/help/ai/billing/open", json={},
                                             headers={"X-CSRF-Token": "test-csrf"})
            self.assertEqual(response.status_code, 200, response.get_json())
            self.assertEqual(len(calls), 2)
            self.assertIn("/subscription/sync-website", calls[0][1])
            self.assertIn("/api/v1/ai/billing/handoff/umn-test-123", calls[1][1])
            self.assertEqual(calls[0][2]["subscription"]["status"], "ACTIVE")
        finally:
            temp.cleanup()

    def test_ai_usage_proxy_requires_login(self):
        anonymous = self.app.test_client()
        response = anonymous.get("/api/help/ai/usage")
        self.assertEqual(response.status_code, 401)

    def test_ai_usage_proxy_returns_admin_monthly_counters(self):
        usage = {"period": "2026-12", "limits": {"messages": 200, "tokens": 200000, "processing_seconds": 6000},
                 "used": {"messages": 3, "tokens": 1200, "processing_seconds": 24},
                 "remaining": {"messages": 197, "tokens": 198800, "processing_seconds": 5976},
                 "reset_at": "2027-01-01T00:00:00Z", "daily": [], "events": []}

        class FakeResponse:
            ok = True
            status_code = 200
            def json(self):
                return {"ok": True, "usage": usage}

        with patch.dict(MODULE.os.environ, {"UMN_INSTANCE_ID": "umn-test-123"}), \
             patch.object(MODULE, "_ai_http_request", return_value=FakeResponse()):
            response = self.client.get("/api/help/ai/usage")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["usage"]["used"]["messages"], 3)

    def test_ai_usage_proxy_syncs_local_premium_before_reading_admin_usage(self):
        temp = tempfile.TemporaryDirectory()
        bank_root = pathlib.Path(temp.name)
        bank_path = bank_root / "bank.sqlite3"
        now = int(time.time())
        connection = sqlite3.connect(str(bank_path))
        connection.execute("""CREATE TABLE subscriptions(
            subscription_id TEXT PRIMARY KEY, owner TEXT NOT NULL, plan TEXT NOT NULL,
            card_id TEXT NOT NULL, status TEXT NOT NULL, amount_minor INTEGER NOT NULL,
            started_at INTEGER NOT NULL, period_start INTEGER NOT NULL, period_end INTEGER NOT NULL,
            next_charge_at INTEGER NOT NULL, carry_tokens INTEGER NOT NULL DEFAULT 0,
            carry_messages INTEGER NOT NULL DEFAULT 0, carry_processing INTEGER NOT NULL DEFAULT 0,
            allowance_tokens INTEGER NOT NULL DEFAULT 1000000,
            allowance_messages INTEGER NOT NULL DEFAULT 10000,
            allowance_processing INTEGER NOT NULL DEFAULT 600000,
            used_tokens INTEGER NOT NULL DEFAULT 0, used_messages INTEGER NOT NULL DEFAULT 0,
            used_processing INTEGER NOT NULL DEFAULT 0, last_charge_reference TEXT,
            cancel_requested_at INTEGER, billing_json TEXT NOT NULL DEFAULT '{}',
            quota_reset_at INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        )""")
        connection.execute(
            """INSERT INTO subscriptions(
               subscription_id,owner,plan,card_id,status,amount_minor,started_at,period_start,
               period_end,next_charge_at,carry_tokens,carry_messages,carry_processing,
               allowance_tokens,allowance_messages,allowance_processing,used_tokens,used_messages,
               used_processing,last_charge_reference,billing_json,quota_reset_at,created_at,updated_at
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("UMN-PREMIUM-" + "A" * 20, "owner", "annual", "UMN-CARD-" + "B" * 18,
             "ACTIVE", 69110, now, now, now + 365 * 86400, now + 365 * 86400,
             0, 0, 0, 1000000, 10000, 600000, 0, 0, 0, "test-ref", "{}", now + 30 * 86400, now, now),
        )
        connection.commit()
        connection.close()
        usage = {"period": "2026-12", "premium": {"active": True},
                 "limits": {"messages": 10000, "tokens": 1000000, "processing_seconds": 600000}}

        class FakeResponse:
            ok = True
            status_code = 200
            def __init__(self, data):
                self.data = data
            def json(self):
                return self.data

        calls = []
        def fake_request(method, url, **kwargs):
            calls.append((method, url, kwargs.get("json")))
            if url.endswith("/subscription/sync-website"):
                return FakeResponse({"ok": True, "active": True, "website_hosting_full": True})
            return FakeResponse({"ok": True, "usage": usage})

        try:
            with patch.dict(MODULE.os.environ, {
                "UMN_INSTANCE_ID": "umn-test-123",
                "UMN_ACCOUNT_LOGIN": "owner",
                "UMN_ADMIN_TAILSCALE_IP": "100.64.0.10",
                "UMN_BANK_DATA": str(bank_root),
            }), patch.object(MODULE, "_ai_http_request", side_effect=fake_request):
                response = self.client.get("/api/help/ai/usage")
            self.assertEqual(response.status_code, 200, response.get_json())
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0][0], "POST")
            self.assertIn("/api/v1/finance/umn-test-123/subscription/sync-website", calls[0][1])
            snapshot = calls[0][2]["subscription"]
            self.assertEqual(snapshot["status"], "ACTIVE")
            self.assertEqual(snapshot["allowance_tokens"], 1000000)
            self.assertNotIn("billing_json", snapshot)
            self.assertNotIn("number", snapshot)
            self.assertNotIn("cvv", snapshot)
            self.assertIn("/api/v1/ai/usage/umn-test-123", calls[1][1])
        finally:
            temp.cleanup()

    def test_chat_stream_forwards_quota_error_and_usage_from_admin(self):
        usage = {"period": "2026-12", "limits": {"messages": 200, "tokens": 200000, "processing_seconds": 6000},
                 "used": {"messages": 200, "tokens": 1500, "processing_seconds": 20},
                 "remaining": {"messages": 0, "tokens": 198500, "processing_seconds": 5980},
                 "exhausted": ["messages"], "reset_at": "2027-01-01T00:00:00Z"}

        class FakeResponse:
            def __init__(self, data, status):
                self.data = data
                self.status_code = status
                self.ok = status < 400
            def json(self):
                return self.data
            def close(self):
                pass

        token = FakeResponse({"ok": True, "token": "one-use"}, 200)
        upstream = FakeResponse({"ok": False, "error": "Ai atins limita lunară de mesaje AI.", "usage": usage}, 429)
        with patch.dict(MODULE.os.environ, {"UMN_INSTANCE_ID": "umn-test-123",
                                            "UMN_ADMIN_TAILSCALE_IP": "100.64.0.10"}), \
             patch.object(MODULE, "_ai_http_request", side_effect=[token, upstream]):
            response = self.client.post("/api/help/chat/stream", json={
                "messages": [{"role": "user", "content": "Salut"}],
                "mode": "local", "provider_slot": 0, "chat_id": "chat-test-123456"
            })
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.get_json()["usage"]["used"]["messages"], 200)

    def test_complete_response_chat_route_returns_full_answer(self):
        class FakeTokenResponse:
            ok = True
            status_code = 200
            def json(self):
                return {"ok": True, "token": "one-use"}

        class FakeChatResponse:
            ok = True
            status_code = 200
            def json(self):
                return {"ok": True, "reply": "Răspuns complet", "action": None, "usage": {"used": {"messages": 1}}}

        with patch.dict(MODULE.os.environ, {"UMN_INSTANCE_ID": "umn-test-123",
                                            "UMN_ADMIN_TAILSCALE_IP": "100.64.0.10"}), \
             patch.object(MODULE, "_ai_http_request", side_effect=[FakeTokenResponse(), FakeChatResponse()]):
            response = self.client.post("/api/help/chat", json={
                "messages": [{"role": "user", "content": "Salut"}],
                "include_context": False, "mode": "local", "provider_slot": 0
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["reply"], "Răspuns complet")

    def test_local_chat_forwards_selected_model_to_admin_token_and_inference(self):
        class FakeTokenResponse:
            ok = True
            status_code = 200
            def json(self):
                return {"ok": True, "token": "one-use"}
        class FakeChatResponse:
            ok = True
            status_code = 200
            def json(self):
                return {"ok": True, "reply": "Gemma answer", "action": None}
        with patch.dict(MODULE.os.environ, {"UMN_INSTANCE_ID": "umn-test-123",
                                            "UMN_ADMIN_TAILSCALE_IP": "100.64.0.10"}), \
             patch.object(MODULE, "_ai_http_request",
                           side_effect=[FakeTokenResponse(), FakeChatResponse()]) as admin_calls:
            response = self.client.post("/api/help/chat", json={
                "messages": [{"role": "user", "content": "Salut"}],
                "include_context": False, "mode": "local", "provider_slot": 0,
                "local_model": "gemma4:e2b"
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["reply"], "Gemma answer")
        self.assertEqual(admin_calls.call_count, 2)
        self.assertEqual(admin_calls.call_args_list[0].kwargs["json"]["local_model"], "gemma4:e2b")
        self.assertEqual(admin_calls.call_args_list[1].kwargs["json"]["local_model"], "gemma4:e2b")

    def test_qwen35_local_chat_is_accepted_and_forwarded_to_admin(self):
        class FakeTokenResponse:
            ok = True
            status_code = 200
            def json(self):
                return {"ok": True, "token": "one-use"}
        class FakeChatResponse:
            ok = True
            status_code = 200
            def json(self):
                return {"ok": True, "reply": "Qwen35 answer", "action": None}
        with patch.dict(MODULE.os.environ, {"UMN_INSTANCE_ID": "umn-test-123",
                                            "UMN_ADMIN_TAILSCALE_IP": "100.64.0.10"}), \
             patch.object(MODULE, "_ai_http_request",
                           side_effect=[FakeTokenResponse(), FakeChatResponse()]) as admin_calls:
            response = self.client.post("/api/help/chat", json={
                "messages": [{"role": "user", "content": "Salut"}],
                "include_context": False, "mode": "local", "provider_slot": 0,
                "local_model": "qwen35:4b"
            })
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["reply"], "Qwen35 answer")
        self.assertEqual(admin_calls.call_count, 2)
        self.assertEqual(admin_calls.call_args_list[0].kwargs["json"]["local_model"], "qwen35:4b")
        self.assertEqual(admin_calls.call_args_list[1].kwargs["json"]["local_model"], "qwen35:4b")

    def test_help_page_includes_local_cloud_selector_and_site_warning(self):
        response = self.client.get("/help")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="aiMode"', response.data)
        self.assertIn(b'id="providerSlot"', response.data)
        self.assertIn(b'id="localModel"', response.data)
        self.assertIn(b'Qwen3-4B', response.data)
        self.assertIn(b'Gemma 4 E2B', response.data)
        self.assertIn(b'Qwen3.5-4B', response.data)
        self.assertIn('Disponibil parțial'.encode('utf-8'), response.data)
        self.assertIn(b'id="localAiWarning"', response.data)
        self.assertIn(b'/api/help/ai/options', response.data)

    def test_local_model_options_are_forwarded_from_admin(self):
        class FakeResponse:
            ok = True
            status_code = 200
            def json(self):
                return {"ok": True, "providers": [],
                        "local_available": True, "local_model": "qwen3:4b",
                        "local_models": [
                            {"id": "qwen3:4b", "label": "Qwen3-4B", "available": True},
                            {"id": "gemma4:e2b", "label": "Gemma 4 E2B", "available": True},
                            {"id": "qwen35:4b", "label": "Qwen3.5-4B", "available": True,
                             "requires_premium": True, "vision": True},
                        ],
                        "distributed_worker_count": 1,
                        "distributed_worker_gpu_count": 0,
                        "distributed_worker_cpu_budget_percent": 90}
        with patch.dict(MODULE.os.environ, {"UMN_INSTANCE_ID": "umn-test-123"}), \
             patch.object(MODULE, "_ai_http_request", return_value=FakeResponse()):
            response = self.client.get("/api/help/ai/options")
        self.assertEqual(response.status_code, 200)
        models = response.get_json()["local_models"]
        self.assertEqual([item["id"] for item in models], ["qwen3:4b", "gemma4:e2b", "qwen35:4b"])

    def test_chat_uses_complete_response_and_animated_waiting_bubble(self):
        response = self.client.get("/help")
        html = response.data.decode("utf-8")
        self.assertIn("typing-dots", html)
        self.assertIn("umn-dot-bounce", html)
        self.assertIn("fetch('/api/help/chat/stream'", html)
        self.assertIn("finalData=data", html)
        self.assertIn("answerEl.textContent=reply", html)
        self.assertIn("liveStats.cache", html)
        self.assertIn("Cache inteligent normalizat HIT", html)
        self.assertIn("generation_tokens_per_second_estimate", html)
        self.assertIn("name==='progress'", html)
        self.assertIn("name==='heartbeat'", html)
        self.assertIn("include_context:includeContext", html)
        self.assertIn("const fmt=n=>new Intl.NumberFormat('ro-RO')", html)
        self.assertIn("stageEl.textContent='Răspuns finalizat'", html)

    def test_local_mode_hides_cloud_controls_and_requires_explicit_warning_acceptance(self):
        response = self.client.get("/help")
        html = response.data.decode("utf-8")
        self.assertIn("providerWrap.hidden=local", html)
        self.assertIn("providerWrap.style.display=local?'none':'grid'", html)
        self.assertIn("aiMode.addEventListener('change'", html)
        self.assertIn("acceptLocalAi", html)

    def test_ai_options_endpoint_requires_login(self):
        anonymous = self.app.test_client()
        response = anonymous.get("/api/help/ai/options")
        self.assertEqual(response.status_code, 401)

    def test_ai_options_expose_colab_gpu_only_to_owner(self):
        class FakeResponse:
            ok = True
            status_code = 200
            def json(self):
                return {
                    "ok": True, "providers": [], "local_available": True,
                    "local_models": [{
                        "id": "qwen3:4b", "available": True, "admin_available": False,
                        "worker_count": 1, "colab_worker_count": 1,
                    }],
                    "compute_devices": [{
                        "id": "gpu-colab-123", "source": "dashbird-colab",
                        "label": "Tesla T4 · Colab", "backend": "cuda",
                        "models": ["qwen3:4b"], "online": True, "inference_ready": True,
                    }],
                    "distributed_worker_count": 1, "distributed_worker_gpu_count": 1,
                }
        with patch.dict(MODULE.os.environ, {
            "UMN_INSTANCE_ID": "umn-test-123",
            "UMN_ADMIN_TAILSCALE_IP": "100.64.0.10",
        }), patch.object(MODULE, "_ai_http_request", return_value=FakeResponse()):
            owner_response = self.client.get("/api/help/ai/options")
        self.assertEqual(owner_response.status_code, 200)
        self.assertEqual(owner_response.get_json()["compute_devices"][0]["id"], "gpu-colab-123")

        admin_app = Flask(__name__)
        admin_app.secret_key = "test-only"
        MODULE.register_help_assistant(admin_app, lambda: {
            "account": {"role": "Admin"}, "dashboard_url": "https://owner.umn.internal"
        })
        admin_client = admin_app.test_client()
        with admin_client.session_transaction() as state:
            state["username"] = "admin"
            state["csrf"] = "test-csrf"
        with patch.dict(MODULE.os.environ, {
            "UMN_INSTANCE_ID": "umn-test-123",
            "UMN_ADMIN_TAILSCALE_IP": "100.64.0.10",
        }), patch.object(MODULE, "_ai_http_request", return_value=FakeResponse()):
            admin_response = admin_client.get("/api/help/ai/options")
        self.assertEqual(admin_response.status_code, 200)
        self.assertEqual(admin_response.get_json()["compute_devices"], [])
        self.assertFalse(admin_response.get_json()["local_available"])
        self.assertEqual(admin_response.get_json()["distributed_worker_gpu_count"], 0)

    def test_role_permissions_gate_mutating_actions(self):
        self.assertTrue(MODULE._role_allows_action("Owner", "send_email"))
        self.assertFalse(MODULE._role_allows_action("Admin", "send_email"))
        self.assertTrue(MODULE._role_allows_action("Admin", "mod_install"))
        self.assertTrue(MODULE._role_allows_action("Moderator", "player_action"))
        self.assertFalse(MODULE._role_allows_action("Moderator", "file_save"))

    def test_dashboard_url_is_taken_from_owner_configuration(self):
        response = self.client.get("/api/help/dashboard-url")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["dashboard_url"], "https://owner.umn.internal")

    def test_action_approval_requires_server_issued_token(self):
        response = self.client.post("/api/help/approve", json={"token":"forged"})
        self.assertEqual(response.status_code, 409)

    def test_deny_requires_server_issued_token(self):
        response = self.client.post("/api/help/deny", json={"token":"forged"})
        self.assertEqual(response.status_code, 409)


if __name__ == "__main__":
    unittest.main()
