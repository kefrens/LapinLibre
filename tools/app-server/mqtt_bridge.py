# SPDX-License-Identifier: MIT
"""The rabbit on MQTT, with Home Assistant's discovery (the settings' "mqtt" section).

    "mqtt": {
        "host": "192.168.1.5", "port": 1883, "username": "", "password": "",
        "prefix": "lapinlibre",              # the rabbit's topics: <prefix>/...
        "discovery": "homeassistant",        # Home Assistant's discovery prefix ("" for none)
        "name": "Rabbit",                    # the device's name in Home Assistant
        "rabbit_url": "http://192.168.1.42", # the rabbit's web page, for the volume and sleep
        "rabbit_password": ""                # its web password, when it has one
    }

What it offers (each is announced to Home Assistant, retained, under <discovery>/<component>/...):

    nose     light (RGB)    <prefix>/nose/set     JSON {"state": "ON"|"OFF", "color": {"r", "g", "b"}}
    volume   number 0-100   <prefix>/volume/set   the rabbit's web API (volume_set)
    ears     2 numbers 0-16 <prefix>/ears/left/set, <prefix>/ears/right/set
    speak    text           <prefix>/speak/set    the text to say
    sleep    switch         <prefix>/sleep/set    ON or OFF: the rabbit's web API (sleep, wakeup)
    button   event          <prefix>/button       {"event_type": "click"|"double"|"multiple"|"long"}
    tag      event          <prefix>/tag          {"event_type": "tag", "tag": "<16 hex digits>"}
    online   binary sensor  <prefix>/status       online or offline (also every entity's availability)

The nose, the ears and the speech go through the platform: the server takes interactive mode
for the command and gives it back, which interrupts an application that runs. The paho-mqtt
package is needed (pip install paho-mqtt); without it the server runs without MQTT.
"""

import base64
import importlib.util
import json
import re
import threading
import urllib.parse
import urllib.request

BUTTONS = {"SIMPLE": "click", "DOUBLE": "double", "TRIPLE": "triple", "MULTIPLE": "multiple", "LONG_START": "long"}
BUTTON_RE = re.compile(r"buttonCallback \{ type: (\w+)")
TOPIC_RE = re.compile(r"[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*")
HOST_RE = re.compile(r"[A-Za-z0-9.:-]{1,253}")
SECRETS = ("password", "rabbit_password")
TAG_RE = re.compile(r'rfidCallback \{ id: "([0-9A-Fa-f]{16})"[^}]*direction: IN')


def settings_of(all_settings):
    s = {"host": "", "port": 1883, "username": "", "password": "", "prefix": "lapinlibre", "discovery": "homeassistant",
         "name": "Rabbit", "rabbit_url": "", "rabbit_password": ""}
    given = all_settings.get("mqtt")
    if isinstance(given, dict):
        s.update({k: v for k, v in given.items() if k in s})
    return s


def available():
    """Whether paho-mqtt is installed."""
    return importlib.util.find_spec("paho") is not None and importlib.util.find_spec("paho.mqtt") is not None


def check(new):
    """The mqtt section as the console sends it, checked; raises ValueError(why)."""
    if not isinstance(new, dict):
        raise ValueError("the MQTT settings must be an object")
    unknown = set(new) - set(settings_of({}))
    if unknown:
        raise ValueError(f"unknown MQTT settings: {', '.join(sorted(unknown))}")
    host = new.get("host", "")
    if not isinstance(host, str) or (host and not HOST_RE.fullmatch(host)):
        raise ValueError("the broker is a host name or an address")
    port = new.get("port", 1883)
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise ValueError("the port is 1 to 65535")
    for key in ("username", "password", "name", "rabbit_password"):
        v = new.get(key, "")
        if not isinstance(v, str) or len(v) > 128 or any(c in v for c in "\r\n"):
            raise ValueError(f"{key} is one line of 128 characters at most")
    if not TOPIC_RE.fullmatch(new.get("prefix", "lapinlibre") or ""):
        raise ValueError("the prefix is letters, digits, '_', '-' and '/', without + or #")
    d = new.get("discovery", "homeassistant")
    if not isinstance(d, str) or (d and not TOPIC_RE.fullmatch(d)):
        raise ValueError("the discovery prefix is letters, digits, '_', '-' and '/', or empty")
    url = new.get("rabbit_url", "")
    if not isinstance(url, str) or (url and not re.fullmatch(r"http://[A-Za-z0-9.:-]+/?", url)):
        raise ValueError("the rabbit's address is http://<its address>")
    return new


def discovery(s, uid="lapinlibre"):
    """The Home Assistant discovery messages: [(topic, config dict)]."""
    p = s["prefix"]
    device = {"identifiers": [uid], "name": s["name"], "manufacturer": "LapinLibre", "model": "Karotz"}
    avail = {"availability_topic": f"{p}/status"}

    def entity(component, key, extra, with_availability=True):
        config = {"name": extra.pop("name"), "unique_id": f"{uid}_{key}", "device": device, **extra}
        if with_availability:
            config.update(avail)
        return (f"{s['discovery']}/{component}/{uid}/{key}/config", config)

    return [
        entity("light", "nose", {"name": "Nose", "schema": "json", "command_topic": f"{p}/nose/set",
                                 "state_topic": f"{p}/nose/state", "supported_color_modes": ["rgb"]}),
        entity("number", "volume", {"name": "Volume", "command_topic": f"{p}/volume/set", "state_topic": f"{p}/volume/state",
                                    "min": 0, "max": 100, "step": 5, "icon": "mdi:volume-high"}),
        entity("number", "ear_left", {"name": "Left ear", "command_topic": f"{p}/ears/left/set",
                                      "state_topic": f"{p}/ears/left/state", "min": 0, "max": 16, "icon": "mdi:rabbit"}),
        entity("number", "ear_right", {"name": "Right ear", "command_topic": f"{p}/ears/right/set",
                                       "state_topic": f"{p}/ears/right/state", "min": 0, "max": 16, "icon": "mdi:rabbit"}),
        entity("text", "speak", {"name": "Say", "command_topic": f"{p}/speak/set", "max": 255, "icon": "mdi:account-voice"}),
        entity("switch", "sleep", {"name": "Asleep", "command_topic": f"{p}/sleep/set", "state_topic": f"{p}/sleep/state",
                                   "icon": "mdi:sleep"}),
        entity("event", "button", {"name": "Head button", "state_topic": f"{p}/button",
                                   "event_types": sorted(set(BUTTONS.values()))}),
        entity("event", "tag", {"name": "Tag", "state_topic": f"{p}/tag", "event_types": ["tag"], "icon": "mdi:nfc"}),
        entity("binary_sensor", "online", {"name": "Online", "state_topic": f"{p}/status", "payload_on": "online",
                                           "payload_off": "offline", "device_class": "connectivity"}, with_availability=False),
    ]


class Bridge:
    """Between the MQTT broker and the platform. `client` is a paho-mqtt Client (or a stand-in with
    the same methods); `rabbit_get(endpoint, params)` calls the rabbit's web API."""

    def __init__(self, platform, apps, client, log=print, rabbit_get=None):
        self.platform, self.apps, self.client, self.log = platform, apps, client, log
        self.s = settings_of(apps.settings)
        self.p = self.s["prefix"]
        self.rabbit_get = rabbit_get or self.web_api
        self.lock = threading.Lock()        # one interactive command at a time
        self.online = None
        self.connected = False
        client.on_connect = self.on_connect
        client.on_message = self.on_message
        client.on_disconnect = self.on_disconnect
        client.will_set(f"{self.p}/status", "offline", retain=True)
        if self.s["username"]:
            client.username_pw_set(self.s["username"], self.s["password"] or None)

    def start(self):
        self.client.connect_async(self.s["host"], int(self.s["port"]))
        self.client.loop_start()
        self.log(f"mqtt: connecting to {self.s['host']}:{self.s['port']}")

    def stop(self):
        self.client.publish(f"{self.p}/status", "offline", retain=True)
        self.client.disconnect()
        self.client.loop_stop()

    def on_disconnect(self, client, userdata, *args):
        self.connected = False

    def on_connect(self, client, userdata, flags, reason, properties=None):
        self.log(f"mqtt: connected ({reason})")
        self.connected = not getattr(reason, "is_failure", False)
        if self.s["discovery"]:
            for topic, config in discovery(self.s):
                client.publish(topic, json.dumps(config), retain=True)
        client.subscribe(f"{self.p}/+/set")
        client.subscribe(f"{self.p}/ears/+/set")
        self.online = None
        self.tick()

    def tick(self):
        """Publishes online or offline when the rabbit's login changes (called with each message
        from the controller and after a connection)."""
        online = bool(self.platform.logged_in)
        if online != self.online:
            self.online = online
            self.client.publish(f"{self.p}/status", "online" if online else "offline", retain=True)

    def on_event(self, text):
        """A message from the controller: the button and unknown tags become events."""
        self.tick()
        m = BUTTON_RE.search(text)
        if m and m.group(1) in BUTTONS:
            self.client.publish(f"{self.p}/button", json.dumps({"event_type": BUTTONS[m.group(1)]}))
        m = TAG_RE.search(text)
        if m:
            self.client.publish(f"{self.p}/tag", json.dumps({"event_type": "tag", "tag": m.group(1).upper()}))

    def on_message(self, client, userdata, msg):
        topic = msg.topic[len(self.p) + 1:] if msg.topic.startswith(self.p + "/") else ""
        payload = msg.payload.decode("utf-8", "replace").strip()
        # The broker's thread must not wait for the rabbit.
        threading.Thread(target=self.command, args=(topic, payload), daemon=True).start()

    def command(self, topic, payload):
        try:
            self.do(topic, payload)
        except (ValueError, RuntimeError, ConnectionError, OSError) as e:
            self.log(f"mqtt: {topic}: {e}")

    def do(self, topic, payload):
        if topic == "nose/set":
            data = json.loads(payload) if payload.startswith("{") else {"state": payload}
            if data.get("state", "ON") == "OFF":
                color = "000000"
            else:
                c = data.get("color") or {"r": 255, "g": 136, "b": 0}
                color = "".join(f"{max(0, min(255, int(c.get(k, 0)))):02X}" for k in ("r", "g", "b"))
            self.interactive("led", [color])
            state = {"state": "OFF"} if color == "000000" else {"state": "ON", "color_mode": "rgb",
                                                              "color": {k: int(color[i:i + 2], 16) for k, i in (("r", 0), ("g", 2), ("b", 4))}}
            self.client.publish(f"{self.p}/nose/state", json.dumps(state), retain=True)
        elif topic in ("ears/left/set", "ears/right/set"):
            pos = max(0, min(16, int(float(payload))))
            side = topic.split("/")[1]
            self.ears = getattr(self, "ears", {"left": 0, "right": 0})
            self.ears[side] = pos
            self.interactive("ears", [str(self.ears["left"]), str(self.ears["right"])])
            self.client.publish(f"{self.p}/ears/{side}/state", str(pos), retain=True)
        elif topic == "speak/set":
            if payload:
                self.interactive("say", payload.split())
        elif topic == "volume/set":
            level = max(0, min(100, int(float(payload))))
            self.rabbit_get("volume_set", {"level": str(level)})
            self.client.publish(f"{self.p}/volume/state", str(level), retain=True)
        elif topic == "sleep/set":
            asleep = payload.upper() == "ON"
            self.rabbit_get("sleep" if asleep else "wakeup", {})
            self.client.publish(f"{self.p}/sleep/state", "ON" if asleep else "OFF", retain=True)
        else:
            raise ValueError("unknown topic")

    def interactive(self, cmd, args):
        """A command that needs interactive mode: taken for it, then given back."""
        p = self.platform
        if not p.logged_in:
            raise ConnectionError("the rabbit isn't connected")
        with self.lock:
            took = False
            if p.interactive_id is None:
                p.command("take", ["30"])
                if p.interactive_id is None:
                    raise RuntimeError("the rabbit didn't give interactive mode")
                took = True
            try:
                return p.command(cmd, args)
            finally:
                if took:
                    p.command("release", [])

    def web_api(self, endpoint, params):
        """The rabbit's web API (POST), with its web password when the settings have one."""
        base = self.s["rabbit_url"].rstrip("/")
        if not base:
            raise ValueError('set "rabbit_url" in the mqtt settings for the volume and sleep')
        request = urllib.request.Request(f"{base}/cgi-bin/{endpoint}", data=urllib.parse.urlencode(params).encode(),
                                         headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
        if self.s["rabbit_password"]:
            auth = base64.b64encode(f"admin:{self.s['rabbit_password']}".encode()).decode()
            request.add_header("Authorization", "Basic " + auth)
        with urllib.request.urlopen(request, timeout=30) as r:
            reply = json.loads(r.read().decode() or "{}")
        if str(reply.get("return")) != "0":
            raise RuntimeError(f"the rabbit refused {endpoint}: {reply.get('msg', '?')}")
        return reply


def start(platform, apps, log=print):
    """The bridge, connected, when the settings have mqtt.host and paho-mqtt is installed; else None."""
    s = settings_of(apps.settings)
    if not s["host"]:
        return None
    try:
        import paho.mqtt.client as mqtt
    except ImportError:
        log("mqtt: the settings have a broker but paho-mqtt isn't installed (pip install paho-mqtt): no MQTT")
        return None
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"lapinlibre-{s['prefix']}")
    bridge = Bridge(platform, apps, client, log)
    bridge.start()
    return bridge
