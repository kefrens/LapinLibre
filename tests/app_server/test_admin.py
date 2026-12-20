# SPDX-License-Identifier: MIT
"""tools/app-server/admin.py: the console's API on a real HTTP port, with the example
applications, a temporary settings file and a stand-in for the platform (no protoc needed).

    python3 -I tests/app_server/test_admin.py
"""

import json
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SERVER_DIR = REPO / "tools" / "app-server"
sys.path.insert(0, str(SERVER_DIR))
import admin  # noqa: E402
import app_server  # noqa: E402

TOKEN = "ABCDE-FGHJK-LMNPQ-RSTUV"


class FakePlatform:
    """What the console uses of app_server.Platform."""

    def __init__(self):
        self.lock = threading.Condition()
        self.sock = None
        self.logged_in = False
        self.peer = None
        self.interactive_id = None
        self.events = []
        self.event_count = 0
        self.sent = []
        self.commands = []
        self.renewed = 0

    def send(self, text):
        self.sent.append(text.split(" ", 1)[0])

    def renew_store(self):
        self.renewed += 1

    def command(self, cmd, args):
        self.commands.append((cmd, list(args)))
        if cmd == "events-since":
            since = int(args[0]) if args else self.event_count
            return {"count": self.event_count, "events": self.events[since:]}
        if cmd == "take":
            self.interactive_id = "i1"
            return "code: OK"
        if cmd == "release":
            self.interactive_id = None
            return "code: OK"
        return "ok"

    def receive(self, text):
        self.events.append(text)
        self.event_count += 1


class AdminTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        shutil.copytree(SERVER_DIR / "example-apps", self.tmp / "apps")
        self.settings = self.tmp / "settings.json"
        self.settings.write_text(json.dumps({
            "lang": "en-US", "timezone": "Europe/Paris", "social": {"facebookToken": "keep me"},
            "apps": {"hello": {"secret": "s", "instances": [{"name": "default"}]}},
            "schedules": [{"app": "hello", "weekly": {"day": 1, "hour": 8, "minute": 0}}],
            "messages": [{"id": "m1", "content": "hi"}]}))
        (self.tmp / "uploads").mkdir()
        self.apps = app_server.Apps(self.tmp / "apps", self.settings)
        self.platform = FakePlatform()
        self.access = app_server.Access(self.apps)
        self.logs = []
        self.admin = admin.Admin(self.platform, self.apps, self.access, uploads=self.tmp / "uploads",
                                 log=self.logs.append, make_token=app_server.make_token)

        class Handler(app_server.HttpHandler):
            pass
        Handler.apps, Handler.access, Handler.admin, Handler.uploads = self.apps, self.access, self.admin, self.tmp / "uploads"
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def call(self, path, body=None, headers=None, raw=None):
        h = dict(headers or {})
        data = None
        if body is not None or raw is not None:
            data = raw if raw is not None else json.dumps(body).encode()
            h.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(self.base + path, data=data, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def api(self, path, body=None, code=200, **kw):
        status, _, data = self.call("/admin/api/" + path, body, **kw)
        self.assertEqual(status, code, data)
        return json.loads(data)

    def test_page_and_files(self):
        for path, kind in (("/admin", "text/html"), ("/admin/", "text/html"), ("/admin/app.js", "text/javascript"),
                           ("/admin/style.css", "text/css")):
            status, headers, body = self.call(path)
            self.assertEqual(status, 200, path)
            self.assertTrue(headers["Content-Type"].startswith(kind), path)
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(self.call("/admin/../app_server.py")[0], 404)
        self.assertEqual(self.call("/admin/admin.py")[0], 404)

    def test_page_inserts_no_html(self):
        js = (SERVER_DIR / "admin" / "app.js").read_text()
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            self.assertNotIn(bad, js)

    def test_state(self):
        self.platform.logged_in, self.platform.peer = True, "192.168.1.42"
        self.platform.receive("buttonCallback { type: LONG_START }")
        state = self.api("state")
        self.assertEqual(state["rabbit"], {"connected": False, "logged_in": True, "address": "192.168.1.42",
                                           "interactive": False})
        self.assertEqual([a["key"] for a in state["apps"]], ["devicetest", "hello"])
        self.assertEqual(state["settings"]["schedules"][0]["app"], "hello")
        self.assertEqual((state["token"], state["event_count"], state["asr_last"]), ("", 1, False))
        self.assertNotIn("secret", json.dumps(state))
        self.assertNotIn("keep me", json.dumps(state))

    def test_events_report_unknown_tags(self):
        self.platform.receive('callback { rfidCallback { id: "e0040100c0ffee42" direction: IN } }')
        self.platform.receive("buttonCallback { type: CLICK }")
        news = self.api("events?since=0")
        self.assertEqual((news["count"], news["tags"]), (2, ["E0040100C0FFEE42"]))
        self.assertEqual(self.api("events?since=2")["events"], [])

    def test_save_merges_writes_atomically_and_pushes(self):
        self.platform.logged_in = True
        before = self.settings.read_text()
        reply = self.api("settings", {"apps": {"hello": {"instances": [
            {"name": "default"}, {"name": "tag", "rfid": "e0040100c0ffee42", "voice": "say hello", "params": {"a": "1"}}]}},
            "lang": "fr-FR"})
        self.assertEqual(reply, {"ok": True, "pushed": ["config"]})
        saved = json.loads(self.settings.read_text())
        self.assertEqual(saved["apps"]["hello"], {"secret": "s", "instances": [
            {"name": "default"}, {"name": "tag", "rfid": "E0040100C0FFEE42", "voice": "say hello", "params": {"a": "1"}}]})
        self.assertEqual((saved["lang"], saved["social"], saved["messages"]), ("fr-FR", {"facebookToken": "keep me"}, [{"id": "m1", "content": "hi"}]))
        self.assertEqual((self.tmp / "settings.json.bak").read_text(), before)
        self.assertEqual(self.apps.settings["lang"], "fr-FR")
        self.assertEqual(self.platform.sent, ["config"])
        self.assertEqual(list(self.tmp.glob("*.tmp")), [])

    def test_schedules_are_sent_only_when_they_change(self):
        self.platform.logged_in = True
        self.api("settings", {"schedules": [{"app": "hello", "weekly": {"day": 1, "hour": 8, "minute": 0}}]})
        self.assertEqual(self.platform.sent, [])
        reply = self.api("settings", {"schedules": [{"app": "hello", "every": 3600}], "timezone": "Europe/London"})
        self.assertEqual(reply["pushed"], ["schedules"])

    def test_empty_zone_leaves_it_to_the_rabbit(self):
        self.platform.logged_in = True
        self.assertEqual(self.api("settings", {"timezone": ""})["pushed"], ["schedules"])
        self.assertNotIn("timezone", json.loads(self.settings.read_text()))
        self.assertNotIn("gmt:", self.apps.schedule_text())

    def test_saved_without_a_rabbit(self):
        self.assertEqual(self.api("settings", {"lang": "de-DE"})["pushed"], [])

    def test_bad_settings_are_refused_and_nothing_is_written(self):
        before = self.settings.read_text()
        for body, word in (
                ({"token": "x"}, "doesn't change"),
                ({"lang": "french"}, "lang"),
                ({"timezone": "Europe/Paris; rm"}, "timezone"),
                ({"playsounds": "yes"}, "playsounds"),
                ({"apps": {"hello": {"secret": "x"}}}, "only changes the instances"),
                ({"apps": {"hello": {"instances": [{"name": "a b"}]}}}, "instance name"),
                ({"apps": {"hello": {"instances": [{"name": "a"}, {"name": "a"}]}}}, "two instances"),
                ({"apps": {"hello": {"instances": [{"name": "a", "rfid": "123"}]}}}, "16 hexadecimal"),
                ({"apps": {"hello": {"instances": [{"name": "a", "rfid": "E0040100C0FFEE42"}]},
                           "devicetest": {"instances": [{"name": "b", "rfid": "e0040100c0ffee42"}]}}}, "on both"),
                ({"apps": {"hello": {"instances": [{"name": "a", "params": {"x": 1}}]}}}, "parameters"),
                ({"apps": {"hello": {"instances": [{"name": "a", "voice": "x\ny"}]}}}, "one line"),
                ({"schedules": [{"app": "hello"}]}, "weekly or every"),
                ({"schedules": [{"app": "hello", "weekly": {"day": 9, "hour": 8, "minute": 0}}]}, "weekly"),
                ({"schedules": [{"app": "hello", "every": 5}]}, "every"),
                ({"schedules": [{"app": "../x", "every": 600}]}, "bad application"),
                ([1, 2], "JSON object")):
            reply = self.api("settings", body, code=400)
            self.assertIn(word, reply["error"], body)
        self.assertEqual(self.settings.read_text(), before)
        self.assertFalse((self.tmp / "settings.json.bak").exists())

    def test_post_needs_json_and_this_origin(self):
        self.assertEqual(self.call("/admin/api/settings", raw=b"lang=fr-FR",
                                   headers={"Content-Type": "application/x-www-form-urlencoded"})[0], 415)
        self.assertEqual(self.call("/admin/api/settings", raw=b"{oops")[0], 400)
        status, _, body = self.call("/admin/api/settings", {"lang": "fr-FR"}, headers={"Origin": "http://evil.example"})
        self.assertEqual(status, 403, body)
        host = self.base.removeprefix("http://")
        self.assertEqual(self.call("/admin/api/settings", {"lang": "fr-FR"}, headers={"Origin": f"http://{host}"})[0], 200)

    def test_broken_settings_file_is_not_overwritten(self):
        self.settings.write_text("{ broken")
        self.assertIn("isn't valid JSON", self.api("settings", {"lang": "fr-FR"}, code=409)["error"])
        self.assertEqual(self.settings.read_text(), "{ broken")

    def test_without_settings_file(self):
        self.apps.settings_path = None
        self.assertIn("--settings", self.api("settings", {"lang": "fr-FR"}, code=409)["error"])
        self.assertEqual(self.call("/admin/api/settings.json")[0], 404)

    def test_download_settings(self):
        status, headers, body = self.call("/admin/api/settings.json")
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertEqual(json.loads(body)["social"], {"facebookToken": "keep me"})

    def test_commands(self):
        self.assertEqual(self.api("command", {"cmd": "run", "args": ["hello", "default"]})["result"], "ok")
        self.assertIn(("run", ["hello", "default"]), self.platform.commands)
        self.assertEqual(self.api("command", {"cmd": "reload"})["result"], "read again (no rabbit to send it to)")
        self.assertEqual(self.platform.renewed, 1)
        for body in ({"cmd": "system", "args": ["SYSTEM_REBOOT"]}, {"cmd": "send-raw"}, {"cmd": "run", "args": []},
                     {"cmd": "run", "args": [1]}):
            self.api("command", body, code=400)

    def test_speak_takes_and_gives_back_interactive_mode(self):
        self.api("speak", {"text": "hello"}, code=409)
        self.platform.logged_in = True
        self.api("speak", {"text": "bonjour le lapin", "lang": "fr-FR"})
        self.assertEqual([c for c, _ in self.platform.commands], ["take", "say-in", "release"])
        self.assertEqual(self.platform.commands[1][1], ["fr-FR", "bonjour", "le", "lapin"])
        self.assertIsNone(self.platform.interactive_id)
        self.api("speak", {"text": ""}, code=400)
        self.api("speak", {"text": "x" * 501}, code=400)
        self.api("speak", {"text": "hi", "lang": "x"}, code=400)

    def test_last_recognition(self):
        self.assertEqual(self.call("/admin/api/asr-last.wav")[0], 404)
        (self.tmp / "uploads" / "asr-last.wav").write_bytes(b"RIFF....WAVE")
        status, headers, body = self.call("/admin/api/asr-last.wav")
        self.assertEqual((status, headers["Content-Type"], body), (200, "audio/wav", b"RIFF....WAVE"))
        self.assertTrue(self.api("state")["asr_last"])

    def test_new_token(self):
        token = self.api("token", {})["token"]
        self.assertRegex(token, app_server.TOKEN_RE)
        self.assertEqual(json.loads(self.settings.read_text())["token"], token)
        self.assertEqual(self.access.token(), token)
        self.assertEqual(self.api("state")["token"], token)

    def test_other_paths_still_work(self):
        self.assertEqual(self.call("/text")[2], b"hello from the app server")
        self.assertEqual(self.call("/admin/api/nothing")[0], 404)


class UpdatesTest(unittest.TestCase):
    """--updates DIR: the offered build's list and files on the HTTP port, behind the token."""

    def setUp(self):
        import updates
        self.tmp = Path(tempfile.mkdtemp())
        key = self.tmp / "usbkey"
        (key / "sound").mkdir(parents=True)
        (key / "build_id").write_text("0123456789abcdef\n")
        (key / "install.conf").write_text("BUILD_ID=0123456789abcdef\nBUILD_VERSION=v0.3.0\n")
        (key / "zImage").write_bytes(b"k" * 1000)
        (key / "sound/ok.mp3").write_bytes(b"ID3")
        (key / "lapinlibre.txt").write_text("WIFI_PASSWORD=secret\n")
        (key / "install-log.txt").write_text("old log\n")
        self.updates = updates.Updates(key)
        apps = app_server.Apps(SERVER_DIR / "example-apps", None)
        self.access = app_server.Access(apps)

        class Handler(app_server.HttpHandler):
            pass
        Handler.apps, Handler.access, Handler.updates = apps, self.access, self.updates
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def get(self, path, headers=None):
        try:
            with urllib.request.urlopen(urllib.request.Request(self.base + path, headers=headers or {}), timeout=10) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_list_and_files(self):
        status, body = self.get("/updates/latest.json")
        m = json.loads(body)
        self.assertEqual((m["build_id"], m["version"], [f["name"] for f in m["files"]]),
                         ("0123456789abcdef", "v0.3.0", ["build_id", "install.conf", "sound/ok.mp3", "zImage"]))
        self.assertEqual(m["size"], sum(f["size"] for f in m["files"]))
        status, text = self.get("/updates/latest.txt")
        lines = text.decode().splitlines()
        self.assertEqual(lines[:2], ["build_id 0123456789abcdef", "version v0.3.0"])
        self.assertRegex(lines[-1], r"^file [0-9a-f]{32} 1000 zImage$")
        self.assertEqual(self.get("/updates/files/zImage"), (200, b"k" * 1000))
        self.assertEqual(self.get("/updates/files/sound/ok.mp3"), (200, b"ID3"))
        for name in ("lapinlibre.txt", "install-log.txt", "../usbkey/zImage", "nothing"):
            self.assertEqual(self.get("/updates/files/" + name)[0], 404, name)

    def test_behind_the_token(self):
        self.access.apps.settings = {"token": TOKEN}
        self.assertEqual(self.get("/updates/latest.txt")[0], 401)
        self.assertEqual(self.get("/updates/latest.txt", {"X-LapinLibre-Token": TOKEN})[0], 200)
        self.access.rabbits = {"127.0.0.1"}
        self.assertEqual(self.get("/updates/files/zImage")[0], 200)

    def test_no_build(self):
        (self.tmp / "usbkey/build_id").unlink()
        self.assertEqual(self.get("/updates/latest.json")[0], 404)
        self.assertIsNone(admin.Admin(None, self.access.apps, self.access, updates=self.updates).update_view())


class AccessRuleTest(unittest.TestCase):
    """Admin.allowed: loopback, or the token; never the rabbit's address alone."""

    def make(self, settings):
        class Apps:
            pass
        apps = Apps()
        apps.settings = settings
        access = app_server.Access(apps)
        return admin.Admin(None, apps, access), access

    def test_without_a_token_only_this_computer(self):
        a, _ = self.make({})
        self.assertTrue(a.allowed("127.0.0.1", {}, ""))
        self.assertTrue(a.allowed("::1", {}, ""))
        self.assertFalse(a.allowed("192.168.1.9", {}, ""))
        self.assertFalse(a.allowed("192.168.1.9", {"X-LapinLibre-Token": "anything"}, ""))

    def test_loopback_only_by_this_computers_name(self):
        # DNS rebinding: a site's name pointed at 127.0.0.1 is still that site.
        a, _ = self.make({})
        for host in ("localhost:8080", "127.0.0.1:8080", "[::1]:8080", "app.localhost"):
            self.assertTrue(a.allowed("127.0.0.1", {"Host": host}, ""), host)
        for host in ("evil.example:8080", "192.168.1.9:8080", "localhost.evil.example"):
            self.assertFalse(a.allowed("127.0.0.1", {"Host": host}, ""), host)

    def test_with_a_token(self):
        a, access = self.make({"token": TOKEN})
        access.rabbits = {"192.168.1.42"}
        self.assertFalse(a.allowed("192.168.1.42", {}, ""))
        self.assertTrue(a.allowed("192.168.1.9", {"X-LapinLibre-Token": TOKEN}, ""))
        self.assertTrue(a.allowed("192.168.1.9", {"Authorization": "Bearer " + TOKEN}, ""))
        self.assertTrue(a.allowed("192.168.1.9", {}, "token=" + TOKEN))
        self.assertFalse(a.allowed("192.168.1.9", {"X-LapinLibre-Token": TOKEN.lower()}, ""))

    def test_refused_over_http(self):
        # The test client is always 127.0.0.1, so the rule is checked through a handler stand-in.
        a, _ = self.make({})

        class Handler:
            client_address = ("192.168.1.9", 5000)
            headers = {}
            code = None

            def send_response(self, code):
                self.code = code

            def send_header(self, *args):
                pass

            def end_headers(self):
                pass

            class wfile:
                data = b""

                @classmethod
                def write(cls, data):
                    cls.data += data
        h = Handler()
        self.assertTrue(a.handle(h, "GET", "/admin/api/state", ""))
        self.assertEqual(h.code, 403)
        self.assertIn(b"until the settings have a token", h.wfile.data)
        h = Handler()
        a.handle(h, "GET", "/admin", "")
        self.assertEqual(h.code, 200)


class MessageStoreReloadTest(unittest.TestCase):
    """reload keeps the messages received since the start unless the file's messages changed."""

    def test_reload_keeps_messages(self):
        class Apps:
            settings = {"messages": [{"id": "m1", "content": "hi"}]}

        p = app_server.Platform.__new__(app_server.Platform)
        p.apps = Apps()
        p.store = app_server.MessageStore(p.apps.settings)
        p.store.answer("NEW", [], "from an app")
        p.renew_store()
        self.assertEqual(len(p.store.messages), 2)
        p.apps.settings = {"messages": [{"id": "m9", "content": "new"}]}
        p.renew_store()
        self.assertEqual([m["id"] for m in p.store.messages], ["m9"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
