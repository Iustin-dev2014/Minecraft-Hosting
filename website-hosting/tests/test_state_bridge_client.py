import importlib.util
import pathlib
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "umn_state_bridge_client_test", ROOT / ".github" / "scripts" / "umn-state-github-bridge.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class StateBridgeClientRetryTests(unittest.TestCase):
    class Response:
        def __init__(self, status, payload=None):
            self.status_code = status
            self._payload = payload or {}

        def json(self):
            return self._payload

    def test_encrypted_request_retries_transient_github_500(self):
        with patch.object(MODULE, "headers", return_value={}), \
             patch.object(MODULE.requests, "get", side_effect=[
                 self.Response(500), self.Response(404), self.Response(404)
             ]) as get, \
             patch.object(MODULE.requests, "put", side_effect=[
                 self.Response(500), self.Response(201)
             ]) as put, \
             patch.object(MODULE.time, "sleep"):
            MODULE.put_file(".umn-state-bridge/requests/test.json", b"encrypted-request", "test")
        self.assertEqual(get.call_count, 3)
        self.assertEqual(put.call_count, 2)

    def test_identical_existing_request_is_treated_as_success_without_duplicate_commit(self):
        import base64
        raw = b"encrypted-request"
        existing = {"sha": "abc123", "content": base64.b64encode(raw).decode()}
        with patch.object(MODULE, "headers", return_value={}), \
             patch.object(MODULE.requests, "get", return_value=self.Response(200, existing)), \
             patch.object(MODULE.requests, "put") as put:
            MODULE.put_file(".umn-state-bridge/requests/test.json", raw, "test")
        put.assert_not_called()

    def test_bridge_response_read_retries_transient_github_500(self):
        expected = {"sha": "response-sha", "content": "e30="}
        with patch.object(MODULE, "headers", return_value={}), \
             patch.object(MODULE.requests, "get", side_effect=[
                 self.Response(500), self.Response(200, expected)
             ]) as get, \
             patch.object(MODULE.time, "sleep"):
            result = MODULE.get_file(".umn-state-bridge/responses/test.json")
        self.assertEqual(result["sha"], "response-sha")
        self.assertEqual(get.call_count, 2)


if __name__ == "__main__":
    unittest.main()
