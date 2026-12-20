# SPDX-License-Identifier: MIT
"""The app server's console: a page at /admin on the HTTP port, and its JSON API at /admin/api/.

It shows the rabbit's connection and recent messages, edits the applications' instances (tags
included, learned from the rabbit's nose), the schedules, the language and the time zone in the
settings file, tries the voice on the rabbit, plays back the last recognition, and shows or renews
the token. Only the standard library.

Who may use it: this computer (a loopback address, asked for as localhost or a loopback address,
so that a site renamed to 127.0.0.1 can't use it), or a client that gives the token (the same
header, bearer or query forms as the rest of the HTTP port). The rabbit's own address is not
enough. Without a token, other computers are refused: set one to open the console to them.
A change (POST) must be JSON (Content-Type application/json), and an Origin header, when the
browser sends one, must name this server: another web site can't post to it.

The settings file is written whole, atomically (a temporary file renamed over it), after the old
one is copied to <file>.bak; then it is read again and what changed is pushed to the rabbit.
"""

import hmac
import ipaddress
import json
import os
import re
import tempfile
import time
import urllib.parse
from pathlib import Path

import assistant
import mqtt_bridge

HERE = Path(__file__).resolve().parent
STATIC = HERE / "admin"
FILES = {"index.html": "text/html; charset=UTF-8", "app.js": "text/javascript; charset=UTF-8",
         "style.css": "text/css; charset=UTF-8"}

NAME_RE = re.compile(r"[A-Za-z0-9_.-]{1,40}")
KEY_RE = re.compile(r"[A-Za-z0-9_.-]{1,64}")
RFID_RE = re.compile(r"[0-9A-Fa-f]{16}")
LANG_RE = re.compile(r"[a-z]{2}-[A-Z]{2}")
ZONE_RE = re.compile(r"[A-Za-z0-9_+/-]{1,64}")
RFID_EVENT_RE = re.compile(r'rfidCallback \{ id: "([0-9A-Fa-f]{16})"')
# What the console may ask the platform to do (Platform.command), with the number of arguments.
COMMANDS = {"run": (1, 2), "info": (0, 0), "reload": (0, 0)}


class Refused(Exception):
    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


def check_settings(new):
    """The console's part of the settings (lang, timezone, playsounds, apps' instances, schedules),
    checked; raises Refused(400, why). Keys it doesn't know are refused, so a typo is not saved."""
    if not isinstance(new, dict):
        raise Refused(400, "the settings must be a JSON object")
    unknown = set(new) - {"lang", "timezone", "playsounds", "apps", "schedules", "assistant", "mqtt"}
    if unknown:
        raise Refused(400, f"the console doesn't change {', '.join(sorted(unknown))}")
    if new.get("lang") != "" and "lang" in new and not (isinstance(new["lang"], str) and LANG_RE.fullmatch(new["lang"])):
        raise Refused(400, "lang must look like fr-FR")
    if new.get("timezone") != "" and "timezone" in new and not (isinstance(new["timezone"], str) and ZONE_RE.fullmatch(new["timezone"])):
        raise Refused(400, "timezone must be a zone name such as Europe/Paris")
    if "playsounds" in new and not isinstance(new["playsounds"], bool):
        raise Refused(400, "playsounds must be true or false")
    try:
        if "assistant" in new:
            assistant.check(new["assistant"])
        if "mqtt" in new:
            mqtt_bridge.check(new["mqtt"])
    except ValueError as e:
        raise Refused(400, str(e))
    tags = {}
    for key, app in (new.get("apps") or {}).items():
        if not KEY_RE.fullmatch(key) or not isinstance(app, dict):
            raise Refused(400, f"bad application {key!r}")
        if set(app) - {"instances"}:
            raise Refused(400, f"{key}: the console only changes the instances")
        names = set()
        for inst in app.get("instances") or []:
            if not isinstance(inst, dict) or set(inst) - {"name", "uuid", "rfid", "voice", "params"}:
                raise Refused(400, f"{key}: an instance has unknown keys")
            name = inst.get("name")
            if not isinstance(name, str) or not NAME_RE.fullmatch(name):
                raise Refused(400, f"{key}: an instance name must be 1 to 40 letters, digits, '.', '_' or '-'")
            if name in names:
                raise Refused(400, f"{key}: two instances are named {name}")
            names.add(name)
            rfid = inst.get("rfid")
            if rfid is not None:
                if not isinstance(rfid, str) or not RFID_RE.fullmatch(rfid):
                    raise Refused(400, f"{key} ({name}): a tag is 16 hexadecimal digits")
                if rfid.upper() in tags:
                    raise Refused(400, f"the tag {rfid.upper()} is on both {tags[rfid.upper()]} and {key} ({name})")
                tags[rfid.upper()] = f"{key} ({name})"
            voice = inst.get("voice")
            if voice is not None and not (isinstance(voice, str) and len(voice) <= 80 and "\n" not in voice):
                raise Refused(400, f"{key} ({name}): the words are one line of 80 characters at most")
            if "uuid" in inst and not isinstance(inst["uuid"], str):
                raise Refused(400, f"{key} ({name}): bad uuid")
            params = inst.get("params")
            if params is not None and not (isinstance(params, dict)
                                           and all(isinstance(k, str) and isinstance(v, str) for k, v in params.items())):
                raise Refused(400, f"{key} ({name}): the parameters are text")
    for s in new.get("schedules") or []:
        if not isinstance(s, dict) or not isinstance(s.get("app"), str):
            raise Refused(400, "a schedule needs an application")
        if not KEY_RE.fullmatch(s["app"]):
            raise Refused(400, f"bad application {s['app']!r} in a schedule")
        if set(s) - {"app", "instance", "weekly", "every"}:
            raise Refused(400, "a schedule has unknown keys")
        if not isinstance(s.get("instance", "default"), str):
            raise Refused(400, "a schedule's instance is a name")
        if "weekly" in s:
            w = s["weekly"]
            ok = (isinstance(w, dict) and set(w) == {"day", "hour", "minute"}
                  and all(isinstance(w[k], int) and not isinstance(w[k], bool) for k in w)
                  and 0 <= w["day"] <= 7 and 0 <= w["hour"] <= 23 and 0 <= w["minute"] <= 59)
            if not ok or "every" in s:
                raise Refused(400, "a weekly schedule is {day 0-7, hour 0-23, minute 0-59}")
        elif "every" in s:
            if not (isinstance(s["every"], int) and not isinstance(s["every"], bool) and 60 <= s["every"] <= 7 * 86400):
                raise Refused(400, "every is a number of seconds, 60 to 604800")
        else:
            raise Refused(400, "a schedule needs weekly or every")
    return new


def write_atomically(path, data):
    """Write data (text) to path through a temporary file in the same folder, renamed over it,
    after copying the old file to <path>.bak."""
    path = Path(path)
    if path.exists():
        backup = path.with_name(path.name + ".bak")
        backup.write_bytes(path.read_bytes())
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class Admin:
    """The console for one server: its platform, applications, access rule and files."""

    def __init__(self, platform, apps, access, uploads=None, log=print, make_token=None, updates=None):
        self.platform, self.apps, self.access = platform, apps, access
        self.uploads = Path(uploads) if uploads else None
        self.log = log
        self.make_token = make_token
        self.bridge = assistant.Bridge(apps)
        self.updates = updates

    # ---- who may ----

    def allowed(self, address, headers, query):
        """A loopback client, or the token given (never the rabbit's address alone)."""
        try:
            if ipaddress.ip_address(address.split("%")[0]).is_loopback and self.loopback_host(headers):
                return True
        except ValueError:
            pass
        token = self.access.token()
        if token is None:
            return False
        given = [headers.get("X-LapinLibre-Token") or ""]
        auth = headers.get("Authorization") or ""
        if auth[:7].lower() == "bearer ":
            given.append(auth[7:].strip())
        given += urllib.parse.parse_qs(query).get("token", [])
        return any(hmac.compare_digest(g.encode(), token.encode()) for g in given if g)

    @staticmethod
    def loopback_host(headers):
        """The Host a loopback client asked for names this computer (localhost or a loopback address).
        Without this, a web page whose name is made to point at 127.0.0.1 (DNS rebinding) would be
        a loopback client of its own origin, and could read the settings or change them."""
        host = headers.get("Host")
        if host is None:
            return True
        name = urllib.parse.urlsplit("//" + host).hostname or ""
        if name == "localhost" or name.endswith(".localhost"):
            return True
        try:
            return ipaddress.ip_address(name).is_loopback
        except ValueError:
            return False

    @staticmethod
    def same_origin(headers):
        origin = headers.get("Origin")
        if not origin:
            return True
        host = headers.get("Host") or ""
        return urllib.parse.urlsplit(origin).netloc == host

    # ---- requests ----

    def handle(self, handler, method, path, query, body=b""):
        """Answers /admin and /admin/...: returns False for other paths."""
        if path != "/admin" and not path.startswith("/admin/"):
            return False
        address = handler.client_address[0]
        try:
            if path in ("/admin", "/admin/") or path.removeprefix("/admin/") in FILES:
                # The page itself has no secret: it asks for the token when the API refuses it.
                name = "index.html" if path in ("/admin", "/admin/") else path.removeprefix("/admin/")
                if method != "GET":
                    raise Refused(405, "use GET")
                self.send(handler, 200, (STATIC / name).read_bytes(), FILES[name])
                return True
            if not self.allowed(address, handler.headers, query):
                if self.access.token() is None:
                    raise Refused(403, "the console answers only this computer until the settings have a token "
                                       "(app_server.py --make-token)")
                raise Refused(401, "token required")
            if method == "POST":
                if not self.same_origin(handler.headers):
                    raise Refused(403, "another site can't change the server")
                if (handler.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
                    raise Refused(415, "send JSON")
                try:
                    data = json.loads(body.decode("utf-8") or "{}")
                except (UnicodeDecodeError, ValueError):
                    raise Refused(400, "the body isn't JSON")
            route = (method, path.removeprefix("/admin/api/"))
            if route == ("GET", "state"):
                return self.json(handler, self.state())
            if route == ("GET", "events"):
                since = urllib.parse.parse_qs(query).get("since", [""])[0]
                news = self.platform.command("events-since", [since] if since.isdigit() else [])
                news["tags"] = rfid_tags(news["events"])
                return self.json(handler, news)
            if route == ("GET", "settings.json"):
                if not self.apps.settings_path:
                    raise Refused(404, "the server runs without a settings file")
                handler.send_response(200)
                data = Path(self.apps.settings_path).read_bytes()
                handler.send_header("Content-Type", "application/json")
                handler.send_header("Content-Disposition", 'attachment; filename="settings.json"')
                handler.send_header("Content-Length", str(len(data)))
                handler.send_header("Cache-Control", "no-store")
                handler.end_headers()
                handler.wfile.write(data)
                return True
            if route == ("GET", "asr-last.wav"):
                wav = self.uploads / "asr-last.wav" if self.uploads else None
                if wav is None or not wav.is_file():
                    raise Refused(404, "no recognition kept yet")
                self.send(handler, 200, wav.read_bytes(), "audio/wav")
                return True
            if route == ("POST", "settings"):
                return self.json(handler, self.save(data))
            if route == ("POST", "command"):
                return self.json(handler, self.command(data))
            if route == ("POST", "speak"):
                return self.json(handler, self.speak(data))
            if route == ("POST", "assistant/try"):
                return self.json(handler, self.try_assistant(data))
            if route == ("POST", "token"):
                return self.json(handler, self.new_token())
            raise Refused(404, "not found")
        except Refused as e:
            self.json(handler, {"ok": False, "error": str(e)}, e.code)
            return True

    def send(self, handler, code, data, ctype):
        handler.send_response(code)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Length", str(len(data)))
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("X-Frame-Options", "DENY")
        handler.send_header("Content-Security-Policy", "default-src 'self'; media-src 'self' blob:; frame-ancestors 'none'")
        handler.end_headers()
        handler.wfile.write(data)

    def json(self, handler, obj, code=200):
        self.send(handler, code, (json.dumps(obj) + "\n").encode(), "application/json")
        return True

    # ---- what the API does ----

    def state(self):
        p, s = self.platform, self.apps.settings
        apps = []
        for key in self.apps.keys():
            d = self.apps.descriptor(key)
            if d is None:
                continue
            apps.append({"key": key, "name": d["name"], "version": d["version"], "deployment": d["deployment"],
                         "instances": self.apps.instances(key)})
        with p.lock:
            events, count = list(p.events[-50:]), p.event_count
        return {
            "ok": True,
            "rabbit": {"connected": p.sock is not None, "logged_in": p.logged_in, "address": p.peer or "",
                       "interactive": p.interactive_id is not None},
            "apps": apps,
            "settings": {"lang": s.get("lang", ""), "timezone": s.get("timezone", ""),
                         "playsounds": s.get("playsounds", True), "schedules": s.get("schedules", []),
                         "wakeup": s.get("wakeup", [])},
            "assistant": self.assistant_view(),
            "update": self.update_view(),
            "mqtt": self.mqtt_view(),
            "settings_file": str(self.apps.settings_path or ""),
            "token": self.access.token() or "",
            "asr_last": bool(self.uploads and (self.uploads / "asr-last.wav").is_file()),
            "events": events, "event_count": count, "time": int(time.time()),
        }

    def read_file(self):
        if not self.apps.settings_path:
            raise Refused(409, "the server runs without a settings file: start it with --settings FILE")
        path = Path(self.apps.settings_path)
        try:
            current = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except ValueError as e:
            raise Refused(409, f"the settings file isn't valid JSON ({e}); fix it by hand first")
        if not isinstance(current, dict):
            raise Refused(409, "the settings file isn't a JSON object; fix it by hand first")
        return path, current

    def save(self, new):
        """Merge the console's part into the settings file, write it, read it again and push what
        changed: config for the applications and language, scheduleConfig for the schedules and
        time zone (it can reset the rabbit, so only when they change)."""
        check_settings(new)
        path, current = self.read_file()
        before = json.loads(json.dumps(current))
        for key in ("lang", "timezone", "playsounds", "schedules"):
            if key in new and new[key] == "":
                current.pop(key, None)      # empty: the rabbit keeps its own (its page's Clock)
            elif key in new:
                current[key] = new[key]
        for name, secrets in (("assistant", ("api_key",)), ("mqtt", mqtt_bridge.SECRETS)):
            if name not in new:
                continue
            section = current.get(name) if isinstance(current.get(name), dict) else {}
            for key, value in new[name].items():
                if key in secrets and value == "":
                    continue                # empty: the secret kept as it is
                section[key] = value
            current[name] = section
        for key, app in (new.get("apps") or {}).items():
            entry = current.setdefault("apps", {}).setdefault(key, {})
            entry["instances"] = [{k: (v.upper() if k == "rfid" else v) for k, v in inst.items() if v not in (None, "", {})}
                                  for inst in app.get("instances") or []]
            if not entry["instances"]:
                del entry["instances"]
        write_atomically(path, json.dumps(current, indent=2, ensure_ascii=False) + "\n")
        config_changed = any(before.get(k) != current.get(k) for k in ("apps", "lang", "playsounds"))
        schedule_changed = any(before.get(k) != current.get(k) for k in ("schedules", "timezone"))
        self.apps.reload()
        if before.get("mqtt") != current.get("mqtt"):
            self.restart_mqtt()
        pushed = []
        if self.platform.logged_in:
            try:
                if config_changed:
                    self.platform.send(self.apps.config_text())
                    pushed.append("config")
                if schedule_changed:
                    self.platform.send(self.apps.schedule_text())
                    pushed.append("schedules")
            except (ConnectionError, OSError) as e:
                self.log(f"admin: saved, not sent ({e})")
        self.log(f"admin: settings saved{' and sent (' + ', '.join(pushed) + ')' if pushed else ''}")
        return {"ok": True, "pushed": pushed}

    def command(self, data):
        cmd, args = data.get("cmd"), data.get("args") or []
        if cmd not in COMMANDS or not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            raise Refused(400, f"the console's commands are {', '.join(COMMANDS)}")
        low, high = COMMANDS[cmd]
        if not low <= len(args) <= high:
            raise Refused(400, f"{cmd} takes {low} to {high} arguments")
        try:
            if cmd == "reload":
                # Read the folder and the file again; send them only to a rabbit that is there.
                self.apps.reload()
                self.platform.renew_store()
                if not self.platform.logged_in:
                    return {"ok": True, "result": "read again (no rabbit to send it to)"}
            return {"ok": True, "result": self.platform.command(cmd, args)}
        except (ValueError, RuntimeError, ConnectionError, OSError) as e:
            raise Refused(409, str(e))

    def speak(self, data):
        """Say a text on the rabbit: interactive mode for 60 s, the speech, then the rabbit back."""
        text = data.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 500:
            raise Refused(400, "give a text of 1 to 500 characters")
        lang = data.get("lang")
        if lang is not None and not (isinstance(lang, str) and LANG_RE.fullmatch(lang)):
            raise Refused(400, "lang must look like fr-FR")
        p = self.platform
        if not p.logged_in:
            raise Refused(409, "the rabbit isn't connected")
        took = False
        try:
            if p.interactive_id is None:
                reply = p.command("take", ["60"])
                if p.interactive_id is None:
                    raise Refused(409, f"the rabbit didn't give interactive mode: {reply}")
                took = True
            words = text.split()
            reply = p.command("say-in", [lang] + words) if lang else p.command("say", words)
            return {"ok": True, "result": reply}
        except (ValueError, RuntimeError, ConnectionError, OSError) as e:
            raise Refused(409, str(e))
        finally:
            if took:
                try:
                    p.command("release", [])
                except (ValueError, RuntimeError, ConnectionError, OSError):
                    pass

    def restart_mqtt(self):
        """The MQTT bridge again with the new settings (none without a broker)."""
        old = getattr(self.platform, "mqtt", None)
        if old is not None:
            try:
                old.stop()
            except OSError:
                pass
            self.platform.mqtt = None
        self.platform.mqtt = mqtt_bridge.start(self.platform, self.apps, self.log)

    def mqtt_view(self):
        m = mqtt_bridge.settings_of(self.apps.settings)
        for key in mqtt_bridge.SECRETS:
            m[key + "_set"] = bool(m.pop(key))
        bridge = getattr(self.platform, "mqtt", None)
        m["installed"] = mqtt_bridge.available()
        m["connected"] = bool(bridge and bridge.connected)
        return m

    def update_view(self):
        """The build offered to the rabbit: its id, version and size, or None."""
        m = self.updates.manifest() if self.updates is not None else None
        return {k: m[k] for k in ("build_id", "version", "size")} if m else None

    def assistant_view(self):
        """The assistant's settings without its API key (only whether one is set), and the tools."""
        a = assistant.settings_of(self.apps.settings)
        a["api_key_set"] = bool(a.pop("api_key"))
        a["all_tools"] = list(assistant.TOOLS)
        return a

    def try_assistant(self, data):
        text = data.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 1000:
            raise Refused(400, "give a text of 1 to 1000 characters")
        try:
            answer = self.bridge.chat([{"role": "user", "content": text.strip()}])
        except assistant.AssistantError as e:
            raise Refused(502, str(e))
        self.log(f"admin: assistant tried ({answer['seconds']} s)")
        return {"ok": True, **answer}

    def new_token(self):
        """A new token in the settings file. The rabbit needs it too (its Settings page, or
        SERVER_TOKEN= on the key): until then it is refused at its next login."""
        if self.make_token is None:
            raise Refused(409, "no token maker")
        path, current = self.read_file()
        current["token"] = self.make_token()
        write_atomically(path, json.dumps(current, indent=2, ensure_ascii=False) + "\n")
        self.apps.reload()
        self.log("admin: new token saved")
        return {"ok": True, "token": current["token"]}


def rfid_tags(events):
    """The tags in rfidCallback messages (tags no instance has), newest last."""
    return [m.group(1).upper() for e in events for m in [RFID_EVENT_RE.search(e)] if m]
