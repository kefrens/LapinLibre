# SPDX-License-Identifier: MIT
"""tools/app-server/mqtt_bridge.py with a stand-in MQTT client and platform: Home Assistant's
discovery, the events, and the commands.

    python3 -I tests/app_server/test_mqtt.py
"""

import json
import sys
import threading
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "app-server"))
import mqtt_bridge  # noqa: E402


class FakeClient:
    def __init__(self):
        self.published, self.subscribed, self.will, self.auth = [], [], None, None
        self.on_connect = self.on_message = None

    def will_set(self, topic, payload, retain=False):
        self.will = (topic, payload, retain)

    def username_pw_set(self, user, password):
        self.auth = (user, password)

    def connect_async(self, host, port):
        self.where = (host, port)

    def loop_start(self):
        pass

    def publish(self, topic, payload, retain=False):
        self.published.append((topic, payload, retain))

    def subscribe(self, topic):
        self.subscribed.append(topic)

    def last(self, topic):
        return [p for t, p, _ in self.published if t == topic][-1]


class FakePlatform:
    def __init__(self):
        self.logged_in, self.interactive_id, self.commands = True, None, []

    def command(self, cmd, args):
        self.commands.append((cmd, list(args)))
        if cmd == "take":
            self.interactive_id = "i1"
        if cmd == "release":
            self.interactive_id = None
        return "code: OK"


class Apps:
    settings = {"mqtt": {"host": "192.168.1.5", "username": "ha", "password": "pw", "name": "Lapin du salon",
                         "rabbit_url": "http://192.168.1.42"}}


class Msg:
    def __init__(self, topic, payload):
        self.topic, self.payload = topic, payload.encode()


class BridgeTest(unittest.TestCase):
    def setUp(self):
        self.client, self.platform, self.web = FakeClient(), FakePlatform(), []
        self.logs = []
        self.bridge = mqtt_bridge.Bridge(self.platform, Apps(), self.client, log=self.logs.append,
                                         rabbit_get=lambda e, p: self.web.append((e, p)) or {"return": "0"})

    def send(self, topic, payload):
        self.bridge.on_message(self.client, None, Msg(topic, payload))
        for _ in range(100):
            if not [t for t in threading.enumerate() if t is not threading.main_thread() and t.daemon and t.is_alive()]:
                break
            time.sleep(0.02)

    def test_connect_announces_and_subscribes(self):
        self.assertEqual(self.client.will, ("lapinlibre/status", "offline", True))
        self.assertEqual(self.client.auth, ("ha", "pw"))
        self.bridge.on_connect(self.client, None, None, 0)
        configs = {t: json.loads(p) for t, p, retain in self.client.published if t.endswith("/config") and retain}
        self.assertEqual(len(configs), 9)
        light = configs["homeassistant/light/lapinlibre/nose/config"]
        self.assertEqual((light["schema"], light["command_topic"], light["device"]["name"], light["availability_topic"]),
                         ("json", "lapinlibre/nose/set", "Lapin du salon", "lapinlibre/status"))
        self.assertNotIn("availability_topic", configs["homeassistant/binary_sensor/lapinlibre/online/config"])
        self.assertEqual(self.client.subscribed, ["lapinlibre/+/set", "lapinlibre/ears/+/set"])
        self.assertEqual(self.client.last("lapinlibre/status"), "online")
        self.platform.logged_in = False
        self.bridge.tick()
        self.assertEqual(self.client.last("lapinlibre/status"), "offline")

    def test_events(self):
        self.bridge.on_event("callback { buttonCallback { type: DOUBLE } }")
        self.assertEqual(json.loads(self.client.last("lapinlibre/button")), {"event_type": "double"})
        self.bridge.on_event('callback { rfidCallback { id: "e0040100c0ffee42" content: "" direction: IN app: 0 } }')
        self.assertEqual(json.loads(self.client.last("lapinlibre/tag")), {"event_type": "tag", "tag": "E0040100C0FFEE42"})
        self.bridge.on_event('callback { rfidCallback { id: "e0040100c0ffee42" direction: OUT } }')
        self.assertEqual(len([t for t, _, _ in self.client.published if t == "lapinlibre/tag"]), 1)

    def test_nose_ears_speak_through_interactive_mode(self):
        self.send("lapinlibre/nose/set", json.dumps({"state": "ON", "color": {"r": 255, "g": 0, "b": 16}}))
        self.assertEqual(self.platform.commands, [("take", ["30"]), ("led", ["FF0010"]), ("release", [])])
        self.assertEqual(json.loads(self.client.last("lapinlibre/nose/state"))["color"], {"r": 255, "g": 0, "b": 16})
        self.send("lapinlibre/nose/set", json.dumps({"state": "OFF"}))
        self.assertEqual(self.platform.commands[-2], ("led", ["000000"]))
        self.send("lapinlibre/ears/left/set", "9")
        self.assertEqual(self.platform.commands[-2], ("ears", ["9", "0"]))
        self.send("lapinlibre/speak/set", "bonjour tout le monde")
        self.assertEqual(self.platform.commands[-2], ("say", ["bonjour", "tout", "le", "monde"]))
        self.assertIsNone(self.platform.interactive_id)

    def test_volume_and_sleep_through_the_web_api(self):
        self.send("lapinlibre/volume/set", "55")
        self.send("lapinlibre/sleep/set", "ON")
        self.send("lapinlibre/sleep/set", "OFF")
        self.assertEqual(self.web, [("volume_set", {"level": "55"}), ("sleep", {}), ("wakeup", {})])
        self.assertEqual(self.client.last("lapinlibre/sleep/state"), "OFF")

    def test_rabbit_away_or_bad_values(self):
        self.platform.logged_in = False
        self.send("lapinlibre/speak/set", "hello")
        self.send("lapinlibre/volume/set", "loud")
        self.send("lapinlibre/other/set", "x")
        self.assertEqual(self.platform.commands, [])
        self.assertEqual(len(self.logs), 3)

    def test_without_a_broker_or_paho(self):
        class NoMqtt:
            settings = {}
        self.assertIsNone(mqtt_bridge.start(self.platform, NoMqtt()))


class CheckTest(unittest.TestCase):
    def test_check(self):
        mqtt_bridge.check({"host": "192.168.1.5", "port": 1883, "prefix": "home/rabbit", "discovery": "", "rabbit_url": "http://192.168.1.42"})
        for bad in ({"host": "a b"}, {"port": 0}, {"port": "1883"}, {"prefix": "a/#"}, {"prefix": ""}, {"discovery": "+"},
                    {"rabbit_url": "https://x"}, {"password": "a\nb"}, {"other": 1}, []):
            with self.assertRaises(ValueError, msg=bad):
                mqtt_bridge.check(bad)


class ConsoleTest(unittest.TestCase):
    """The console's home-automation screen: settings saved without showing the passwords."""

    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import test_admin
        self.case = test_admin.AdminTest("test_state")
        self.case.setUp()

    def tearDown(self):
        self.case.tearDown()

    def test_save(self):
        c = self.case
        view = c.api("state")["mqtt"]
        self.assertEqual((view["host"], view["password_set"], view["connected"]), ("", False, False))
        c.api("settings", {"mqtt": {"host": "", "username": "ha", "password": "pw1", "rabbit_password": "rp"}})
        view = c.api("state")["mqtt"]
        self.assertEqual((view["username"], view["password_set"], view["rabbit_password_set"]), ("ha", True, True))
        state = json.dumps(c.api("state"))
        self.assertNotIn("pw1", state)
        self.assertNotIn('"rp"', state)
        c.api("settings", {"mqtt": {"username": "ha2", "password": ""}})
        saved = json.loads(c.settings.read_text())["mqtt"]
        self.assertEqual((saved["username"], saved["password"]), ("ha2", "pw1"))
        c.api("settings", {"mqtt": {"port": 99999}}, code=400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
