"""HTTP API through FastAPI's test client."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import support
from relens.ai import search
from relens.api.app import create_app
from relens.service import Service


class ApiTests(support.ServiceProject, unittest.TestCase):
    def client(self, service=None, **environment):
        with mock.patch.dict(os.environ, environment):
            app = create_app(service or self.service)
        client = TestClient(app, raise_server_exceptions=False)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def test_analyze_keeps_order_and_names_the_model(self):
        body = self.client().post("/v1/analyze", json={"texts": ["pin tụt nhanh", "camera chụp nét"]}).json()
        self.assertEqual(body["model_id"], self.service.manifest["model_id"])
        self.assertEqual([[(a["aspect"], a["sentiment"]) for a in r["aspects"]] for r in body["results"]],
                         [[("BATTERY", "Negative")], [("CAMERA", "Positive")]])

    def test_input_limits(self):
        client = self.client()
        for texts in ([], ["   "], ["a" * 5001], ["pin"] * 65, "pin", [1]):
            self.assertEqual(client.post("/v1/analyze", json={"texts": texts}).status_code, 422, str(texts)[:30])
        for query in ({"q": "pin", "k": 0}, {"q": "pin", "k": 51}, {"q": "pin", "aspect": "NOPE"}, {"q": "x"}, {}):
            self.assertEqual(client.get("/v1/search", params=query).status_code, 422, query)
        self.assertEqual(client.post("/v1/ask", json={"question": "a" * 301}).status_code, 422)

    def test_search_statistics_and_ask(self):
        client = self.client()
        hits = client.get("/v1/search", params={"q": "pin tụt nhanh", "k": 4}).json()["hits"]
        self.assertEqual((len(hits), set(hits[0])), (4, {"review_id", "text", "similarity"}))
        self.assertEqual(len(client.get("/v1/statistics").json()["aspects"]), 10)
        with mock.patch.object(search, "MIN_SIMILARITY", 0.80):
            answer = client.post("/v1/ask", json={"question": "pin có trâu không?"}).json()
            other = client.post("/v1/ask", json={"question": "thời tiết đà nẵng hôm nay"}).json()
        self.assertEqual((answer["status"], other["status"]), ("answered", "out_of_scope"))

    def test_api_key(self):
        client = self.client(RELENS_API_KEY="secret")
        self.assertEqual(client.get("/v1/model").status_code, 401)
        self.assertEqual(client.get("/v1/model", headers={"X-API-Key": "wrong"}).status_code, 401)
        self.assertEqual(client.get("/v1/model", headers={"X-API-Key": "secret"}).status_code, 200)
        self.assertEqual(client.get("/healthz").status_code, 200)

    def test_missing_index_degrades_only_search(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        shutil.copytree(self.root / "models", Path(temporary.name) / "models")
        client = self.client(Service.load(temporary.name, support.HashEmbedder()))
        self.assertEqual(client.post("/v1/analyze", json={"texts": ["pin tốt"]}).status_code, 200)
        reply = client.get("/v1/search", params={"q": "pin tốt"})
        self.assertEqual(reply.status_code, 503)
        self.assertIn("relens.ai.search build", reply.json()["detail"])
        self.assertFalse(client.get("/readyz").json()["search"])

    def test_claude_is_off_unless_enabled(self):
        reply = self.client().post("/v1/ask", json={"question": "pin có trâu không?", "generator": "claude"})
        self.assertEqual(reply.status_code, 503)

    def test_metrics_use_route_templates_and_hold_no_text(self):
        client = self.client()
        client.post("/v1/analyze", json={"texts": ["pin tụt nhanh xyzzy"]})
        client.get("/no/such/path")
        text = client.get("/metrics").text
        self.assertIn('relens_predictions_total{aspect="BATTERY",sentiment="Negative"} 1.0', text)
        self.assertIn('route="/v1/analyze",status="200"', text)
        self.assertIn('route="unmatched",status="404"', text)
        self.assertNotIn("xyzzy", text)
        self.assertNotIn("/no/such/path", text)


if __name__ == "__main__":
    unittest.main()
