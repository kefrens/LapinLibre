# SPDX-License-Identifier: MIT
"""tools/app-server/assistant.py: the settings check and the bridge, against a fake
OpenAI-compatible server; and the console's assistant screen (admin.py).

    python3 -I tests/app_server/test_assistant.py
"""

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "app-server"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import assistant  # noqa: E402


class FakeModel:
    """An OpenAI-compatible /v1/chat/completions that records the requests."""

    def __init__(self, answer="<think>hmm</think>C'est parti pour un peu de douceur.", code=200):
        requests = self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path, dict(self.headers), body))
                data = json.dumps({"model": body["model"], "choices": [{"message": {"role": "assistant", "content": outer.answer}}]}).encode()
                self.send_response(outer.code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass
        self.answer, self.code = answer, code
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Apps:
    def __init__(self, settings):
        self.settings = settings


class BridgeTest(unittest.TestCase):
    def setUp(self):
        self.model = FakeModel()

    def tearDown(self):
        self.model.close()

    def test_chat(self):
        apps = Apps({"lang": "fr-FR", "assistant": {"url": self.model.url, "model": "qwen3:8b", "api_key": "k1",
                                                    "instructions": "Tu es un lapin.", "length": "short"}})
        answer = assistant.Bridge(apps).chat([{"role": "user", "content": "Mets de la musique calme"}])
        self.assertEqual((answer["text"], answer["model"]), ("C'est parti pour un peu de douceur.", "qwen3:8b"))
        path, headers, body = self.model.requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer k1")
        self.assertEqual(body["messages"][0]["role"], "system")
        self.assertIn("Tu es un lapin.", body["messages"][0]["content"])
        self.assertIn("two short sentences", body["messages"][0]["content"])
        self.assertIn("fr-FR", body["messages"][0]["content"])
        self.assertEqual(body["messages"][1], {"role": "user", "content": "Mets de la musique calme"})
        self.assertFalse(body["stream"])

    def test_not_set_up(self):
        with self.assertRaisesRegex(assistant.AssistantError, "API address"):
            assistant.Bridge(Apps({})).chat([{"role": "user", "content": "hi"}])

    def test_server_errors(self):
        self.model.code = 500
        apps = Apps({"assistant": {"url": self.model.url, "model": "m"}})
        with self.assertRaisesRegex(assistant.AssistantError, "HTTP 500"):
            assistant.Bridge(apps).chat([{"role": "user", "content": "hi"}])
        apps = Apps({"assistant": {"url": "http://127.0.0.1:1/v1", "model": "m"}})
        with self.assertRaisesRegex(assistant.AssistantError, "can't be reached"):
            assistant.Bridge(apps, timeout=5).chat([{"role": "user", "content": "hi"}])

    def test_check(self):
        assistant.check({"url": "http://192.168.1.10:11434/v1", "model": "mistral-small3.2", "length": "medium",
                         "relisten": 0, "tools": ["music", "timer"]})
        for bad in ({"url": "file:///etc/passwd"}, {"url": "http://x/ y"}, {"model": "a b"}, {"length": "huge"},
                    {"relisten": 31}, {"relisten": True}, {"tools": ["shell"]}, {"api_key": "a\nb"},
                    {"instructions": "x" * 4001}, {"other": 1}, []):
            with self.assertRaises(ValueError, msg=bad):
                assistant.check(bad)

    def test_defaults(self):
        s = assistant.settings_of({"assistant": {"model": "m", "unknown": 1}})
        self.assertEqual((s["model"], s["length"], s["relisten"], "unknown" in s), ("m", "short", 6, False))


class ConsoleTest(unittest.TestCase):
    """The console's assistant screen, on admin.py's HTTP API."""

    def setUp(self):
        import test_admin
        self.case = test_admin.AdminTest("test_state")
        self.case.setUp()
        self.model = FakeModel(answer="Bonjour !")

    def tearDown(self):
        self.case.tearDown()
        self.model.close()

    def test_save_and_try(self):
        c = self.case
        self.assertEqual(c.api("state")["assistant"]["api_key_set"], False)
        self.assertIn("relisten", c.api("settings", {"assistant": {"relisten": 99}}, code=400)["error"])
        c.api("settings", {"assistant": {"url": self.model.url, "model": "qwen3:8b", "api_key": "sk-1", "tools": ["music"]}})
        view = c.api("state")["assistant"]
        self.assertEqual((view["model"], view["api_key_set"], view["tools"]), ("qwen3:8b", True, ["music"]))
        self.assertNotIn("sk-1", json.dumps(c.api("state")))
        c.api("settings", {"assistant": {"model": "llama3.1:8b", "api_key": ""}})
        saved = json.loads(c.settings.read_text())["assistant"]
        self.assertEqual((saved["model"], saved["api_key"], saved["url"]), ("llama3.1:8b", "sk-1", self.model.url))
        reply = c.api("assistant/try", {"text": "Salut"})
        self.assertEqual((reply["text"], reply["model"]), ("Bonjour !", "llama3.1:8b"))
        c.api("assistant/try", {"text": ""}, code=400)

    def test_try_reports_the_model_server(self):
        c = self.case
        c.api("settings", {"assistant": {"url": "http://127.0.0.1:1/v1", "model": "m"}})
        self.assertIn("can't be reached", c.api("assistant/try", {"text": "hi"}, code=502)["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
