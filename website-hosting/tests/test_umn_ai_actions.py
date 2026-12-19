import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]
ASSISTANT = (ROOT / "scripts" / "umn_help_assistant.py").read_text(encoding="utf-8")
WORKFLOW = (ROOT / ".github" / "workflows" / "hosting-V1.19-umn.yml").read_text(encoding="utf-8")
DISPATCH_WORKFLOW = (ROOT / ".github" / "workflows" / "hosting-dispatch.yml").read_text(encoding="utf-8")
BRIDGE = (ROOT / ".github" / "scripts" / "umn-state-github-bridge.py").read_text(encoding="utf-8")
AI_WORKER = (ROOT / "scripts" / "umn_ai_worker.py").read_text(encoding="utf-8")
AI_WORKER_START = (ROOT / ".github" / "scripts" / "umn-ai-worker-start.sh").read_text(encoding="utf-8")


class UMNAIActionsTests(unittest.TestCase):
    def test_distributed_worker_uses_nonblocking_five_second_heartbeats_and_adaptive_cpu_budget(self):
        self.assertIn('parser.add_argument("--interval", type=int, default=5)', AI_WORKER)
        self.assertIn("psutil.cpu_percent(interval=None)", AI_WORKER)
        self.assertNotIn("psutil.cpu_percent(interval=0.1)", AI_WORKER)
        self.assertIn("then TARGET=75; else TARGET=90; fi", AI_WORKER_START)
        self.assertIn("DEFRAG_ARGS=(--defrag-thold 0.1)", AI_WORKER_START)
        self.assertIn("--sse-ping-interval 5", AI_WORKER_START)

    def test_chat_waits_for_complete_response_and_preserves_user_scroll(self):
        self.assertIn("fetch('/api/help/chat/stream'", ASSISTANT)
        self.assertIn("typing-dots", ASSISTANT)
        self.assertIn("chatIsPinned", ASSISTANT)
        self.assertIn("prefers-reduced-motion", ASSISTANT)
        self.assertIn("liveStats.cache", ASSISTANT)
        self.assertIn("generation_tokens_per_second_estimate", ASSISTANT)
        self.assertIn("name==='heartbeat'", ASSISTANT)

    def test_admin_registry_is_authoritative_for_read_and_write_actions(self):
        self.assertIn("/api/v1/ai/capabilities/", ASSISTANT)
        self.assertIn("def _capability_manifest()", ASSISTANT)
        self.assertIn("def help_inspect_action()", ASSISTANT)
        self.assertIn('capability.get("confirmation") is True', ASSISTANT)
        self.assertIn('capability.get("method") == "GET"', ASSISTANT)

    def test_destructive_actions_require_one_time_approval_token(self):
        self.assertIn("umn_help_pending_action", ASSISTANT)
        self.assertIn("approval_token", ASSISTANT)
        self.assertIn("addon_delete", ASSISTANT)
        self.assertIn("account_user_delete", ASSISTANT)

    def test_mailbox_secrets_are_generated_after_approval_and_not_saved_in_history(self):
        self.assertIn("one_time_secret=secrets.token_urlsafe(28)", ASSISTANT)
        self.assertIn("oneTimeSecretCard", ASSISTANT)
        self.assertIn("Ea nu este adăugată în istoricul conversației.", ASSISTANT)
        self.assertNotIn("history.push({role:'assistant',content:d.one_time_secret", ASSISTANT)

    def test_prompt_history_is_compacted_for_fast_cold_requests(self):
        self.assertIn("def _compact_ai_messages(messages, max_user_chars=1600, max_assistant_chars=450)", ASSISTANT)
        self.assertIn("for item in messages[-2:]", ASSISTANT)
        self.assertIn("max_knowledge_chars=400", ASSISTANT)
        self.assertIn("clean=_compact_ai_messages(clean)", ASSISTANT)

    def test_server_commands_are_owner_admin_only_and_require_explicit_approval(self):
        self.assertIn('"server_command"', ASSISTANT)
        role_block = ASSISTANT.split("def _role_allows_action", 1)[1].split("def register_help_assistant", 1)[0]
        self.assertIn('"server_command"', role_block)
        self.assertIn('if action["name"]=="server_command":', ASSISTANT)
        self.assertIn("maximum 512 caractere", ASSISTANT)
        self.assertIn("approval_token", ASSISTANT)

    def test_tailscale_state_bridge_uses_rsa_wrapped_response_key_across_oidc_refresh(self):
        self.assertIn('RESP_LABEL = b"UMN-STATE-GITHUB-BRIDGE-RESP-v1"', BRIDGE)
        self.assertIn('"response_mode": "rsa-wrapped-v3"', BRIDGE)
        self.assertIn('if "wrapped_key" in envelope:', BRIDGE)
        self.assertIn("private.decrypt(", BRIDGE)
        self.assertIn("Admin wraps the response AES key to this stable per-request RSA key", BRIDGE)

    def test_hosting_restart_cancels_the_previous_long_lived_run_before_replacement(self):
        self.assertIn("group: minecraft-hosting-dispatch-${{ github.run_id }}", DISPATCH_WORKFLOW)
        self.assertIn("cancel_previous:", DISPATCH_WORKFLOW)
        self.assertIn("actions: write", DISPATCH_WORKFLOW)
        self.assertIn("actions/runs/${run_id}/cancel", DISPATCH_WORKFLOW)
        self.assertIn("needs: cancel_previous", DISPATCH_WORKFLOW)

    def test_hosting_user_record_deletion_is_disabled_by_persistent_data_policy(self):
        block = WORKFLOW.split("@app.delete('/api/users/<username>')", 1)[1].split(
            "@app.post('/api/shutdown')", 1
        )[0]
        self.assertIn("@roles('Owner')", block)
        self.assertIn("Persistent-data protection is enabled: Hosting user records cannot be deleted", block)
        self.assertIn("), 403)", block)
        self.assertNotIn("users_data.pop(username, None)", block)

    def test_finance_2fa_popup_uses_exact_checkout_opener_origin(self):
        block = WORKFLOW.split("@app.post('/api/finance/reauth/start')", 1)[1].split(
            "@app.post('/api/finance/reauth/complete')", 1
        )[0]
        self.assertIn("'parent_origin': parent_origin", block)
        self.assertIn("auth[.]api[.]umn[.]internal:8443", block)


if __name__ == "__main__":
    unittest.main()
