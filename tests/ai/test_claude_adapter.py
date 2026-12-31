"""The real Anthropic SDK against a local stub server: request shape and failure handling.

This proves the wire format that we send and how we read replies. It does not prove answer
quality; that needs a paid run of ``python -m relens.ai.evaluate --claude``.
"""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import anthropic

import support  # noqa: F401  (adds the repository to sys.path)
from relens.ai.answer import GenerationError
from relens.ai.claude import ClaudeGenerator

EVIDENCE = [{"key": "R1", "review_id": "secret-internal-id", "text": "Pin tụt nhanh", "clause": "Pin tụt nhanh",
             "aspect": "BATTERY", "sentiment": "Negative"}]
STATISTICS = {"aspects": [], "index_id": "x"}
DRAFT = {"enough_evidence": True, "summary": "Pin yếu.", "claims": [{"statement": "Pin yếu", "review": "R1", "quote": "Pin tụt nhanh"}]}


def message(text, stop_reason="end_turn"):
    content = [{"type": "text", "text": text}] if text else []
    return 200, {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "content": content,
                 "stop_reason": stop_reason, "stop_sequence": None, "usage": {"input_tokens": 120, "output_tokens": 30}}


def error(status, kind):
    return status, {"type": "error", "error": {"type": kind, "message": "stub"}}


class ClaudeAdapterTests(unittest.TestCase):
    def setUp(self):
        case = self
        self.requests, self.reply = [], message(json.dumps(DRAFT))

        class Stub(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                case.requests.append((self.path, dict(self.headers), body))
                status, payload = case.reply
                raw = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.client = anthropic.Anthropic(api_key="test-key", base_url=f"http://127.0.0.1:{self.server.server_port}", max_retries=0)

    def generate(self, model=None):
        return ClaudeGenerator(self.client, model).draft("pin có bền không?", EVIDENCE, STATISTICS)

    def test_reply_is_parsed_and_usage_reported(self):
        made, usage = self.generate()
        self.assertEqual((made.enough_evidence, made.claims[0].quote), (True, "Pin tụt nhanh"))
        self.assertEqual(usage, {"model": "claude-opus-5-6", "input_tokens": 120, "output_tokens": 30})

    def test_request_shape(self):
        self.generate()
        path, headers, body = self.requests[0]
        self.assertTrue(path.startswith("/v1/messages"))
        self.assertIn("server-side-fallback-2026-07-01", {k.lower(): v for k, v in headers.items()}["anthropic-beta"])
        self.assertEqual((body["model"], body["fallbacks"], body["output_config"]["effort"]), ("claude-opus-5-6", "default", "medium"))
        self.assertEqual(body["output_config"]["format"]["type"], "json_schema")
        # These settings return HTTP 400 on the default model.
        self.assertFalse({"temperature", "top_p", "top_k", "tool_choice"} & set(body))

    def test_reviews_are_data_in_the_user_turn_and_internal_ids_stay_here(self):
        self.generate()
        body = self.requests[0][2]
        self.assertNotIn("Pin tụt nhanh", json.dumps(body["system"], ensure_ascii=False))
        sent = json.loads(body["messages"][0]["content"])
        self.assertEqual(sent["reviews"], [{"key": "R1", "text": "Pin tụt nhanh"}])
        self.assertNotIn("secret-internal-id", json.dumps(body))

    def test_haiku_has_no_server_side_fallback(self):
        self.generate("claude-haiku-5-5")
        self.assertNotIn("fallbacks", self.requests[0][2])

    def test_every_failure_becomes_a_generation_error(self):
        whole = json.dumps(DRAFT)       # complete JSON must not hide a bad stop reason
        cases = {"refusal": message("", "refusal"), "refusal after text": message(whole, "refusal"),
                 "schema failure after text": message(whole, "schema_enforcement_failed"), "cut off": message('{"enough_evidence": tr', "max_tokens"),
                 "invalid JSON": message("not json"), "wrong schema": message('{"answer": 1}'),
                 "schema failure": message("{", "schema_enforcement_failed"),
                 "401": error(401, "authentication_error"), "429": error(429, "rate_limit_error"),
                 "400": error(400, "invalid_request_error"), "529": error(529, "overloaded_error")}
        for name, reply in cases.items():
            with self.subTest(name):
                self.reply = reply
                with self.assertRaises(GenerationError) as caught:
                    self.generate()
                self.assertNotIn("test-key", str(caught.exception))

    def test_unreachable_api(self):
        client = anthropic.Anthropic(api_key="test-key", base_url="http://127.0.0.1:9", max_retries=0, timeout=3)
        with self.assertRaisesRegex(GenerationError, "Could not reach"):
            ClaudeGenerator(client).draft("pin?", EVIDENCE, STATISTICS)


if __name__ == "__main__":
    unittest.main()
