import importlib.util
import pathlib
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

    def test_help_page_includes_local_cloud_selector_and_site_warning(self):
        response = self.client.get("/help")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="aiMode"', response.data)
        self.assertIn(b'id="providerSlot"', response.data)
        self.assertIn(b'id="localModel"', response.data)
        self.assertIn(b'Qwen3-4B', response.data)
        self.assertIn(b'Gemma 4 E2B', response.data)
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
                        ],
                        "distributed_worker_count": 1,
                        "distributed_worker_gpu_count": 0,
                        "distributed_worker_cpu_budget_percent": 50}
        with patch.dict(MODULE.os.environ, {"UMN_INSTANCE_ID": "umn-test-123"}), \
             patch.object(MODULE, "_ai_http_request", return_value=FakeResponse()):
            response = self.client.get("/api/help/ai/options")
        self.assertEqual(response.status_code, 200)
        models = response.get_json()["local_models"]
        self.assertEqual([item["id"] for item in models], ["qwen3:4b", "gemma4:e2b"])

    def test_chat_uses_complete_response_and_animated_waiting_bubble(self):
        response = self.client.get("/help")
        html = response.data.decode("utf-8")
        self.assertIn("typing-dots", html)
        self.assertIn("umn-dot-bounce", html)
        self.assertIn("fetch('/api/help/chat/stream'", html)
        self.assertIn("finalData=data", html)
        self.assertIn("answerEl.textContent=reply", html)
        self.assertIn("liveStats.cache", html)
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
