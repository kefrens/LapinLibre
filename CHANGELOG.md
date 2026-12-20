<!-- SPDX-License-Identifier: MIT -->
# Changelog

## Unreleased

### Fixed

- `appctl.py reload` no longer loses the messages that applications added, read or deleted since the server started: the message store is made again only when the settings file's `messages` changed.
- A tag's speech that fails no longer passes for done. The tag listener used to log `tts done` as soon as the text was taken, and a speech server that couldn't be reached gave silence. It now waits for the speech to be played and logs `tts played` or `tts failed`; when it failed, the nose pulses red while the error sound plays. The web API's `tts` still answers at once.
- A speech server that doesn't answer is given up after 3 s instead of 10 s, so the rabbit stops counting as speaking sooner.
- The clock is set again when the first try at boot fails. The start-up tried the time servers once, for 30 s, and a rabbit that got no answer kept a 1970 clock, so every HTTPS request failed, until the next boot. ntpd now runs all the time: it tries again until a time server answers, and keeps the clock right. The start-up logs whether the clock was set.
- immortaldog no longer stops restarting a program after the clock is set back. It measured the 5 s between two starts on the wall clock, so a clock set back by a year made it wait for a year; it now uses the monotonic clock.
- `/dev/null`, `/dev/zero`, `/dev/random`, `/dev/urandom`, `/dev/full`, `/dev/ptmx` and `/dev/tty` are usable by every user again. linuxrc made them mode 0666, but mdev's second scan gave them its default, 0660 root.

### Changed

- The web server, its programs and the tag listener run as the user `web`, not as root. A fault in them no longer gives root on the rabbit. Only `reboot` keeps root for them, through BusyBox's setuid rules in `/etc/busybox.conf`. `setclock` now waits (28 s at most) for the clock that ntpd keeps set, with the same answer. The SSH page reads the keys' public parts that `sshd.sh` writes, and `sshd.sh` makes missing host keys before Dropbear starts. immortaldog passes the arguments after the program on to it.
- At boot the start-up stops its own LED tool as soon as led-daemon is on the bus, and led-daemon goes on pulsing the nose cyan until the clock is set and the rabbit is ready.
- A snapshot copies the camera's picture and leaves `/tmp/picture.jpg` in place: `/tmp` stays root's.
- Speech recognition gets every sample of the microphone: voice-daemon sends 16 kHz audio and says so in the grammar's message (`AsrMsg.rate`), instead of every second byte (8 kHz, with the high frequencies folded back as noise). `asr_server.py` takes either rate; update it with the rabbit, or set `voice.conf` `[asr] rate=8000` to keep an older one, which voice-daemon then feeds filtered 8 kHz audio. A short read from the microphone is padded with mu-law silence (0xFF), not the loudest sample (0x00).
- A long press while music plays pauses it instead of stopping it; the music plays on after the recognition (without the failure sound, which would replace it), unless an application starts.

### Added

- A setup Wi-Fi: when the rabbit can't join its network at the start, it opens an open network `LapinLibre-XXXX` for 15 minutes (`setup_ap.sh`: `wpa_supplicant` as an access point, `udhcpd`, `dnsd` answering every name), where the web page's Settings take the new Wi-Fi. The page shows a banner meanwhile (`setup_wifi` in `lapinlibre/status`). Buildroot's `wpa_supplicant` is now built with AP support. Not tried yet on a real rabbit: the rt73usb driver's access-point mode on kernel 2.6.32 is still to be proved.
- MQTT and Home Assistant: with an `mqtt` section in its settings and the `paho-mqtt` package, the app server announces the rabbit by MQTT discovery (nose, volume, ears, speech, sleep, head button, tags, online) and carries out the commands. The console's Home automation screen sets it up. Nothing changes on the rabbit.
- An update from the web page: `app_server.py --updates DIR` offers a build (a USB key's folder from `build.sh`), and the rabbit's Update section downloads it to its own USB key (`lapinlibre/update`, `lapinlibre/update_start`, and `update_tick.sh` as root from cron), checks each file's MD5, and restarts into the key's install. The key's `lapinlibre.txt` stays; a damaged file leaves the key as it was.
- The assistant's settings: an `assistant` section in the app server's settings (an OpenAI-compatible API, the model, a key, the personality, the answers' length, listening again, the tools allowed), edited and tried on the console's Assistant screen. `assistant.py` asks the model (standard library only). The assistant application on the rabbit is still to come.
- The rabbit keeps its own time zone and wake-up and sleep times: the web page's Clock section (`lapinlibre/clock`, `lapinlibre/clock_set`) writes `/usr/etc/conf/web/clock.conf` and `/etc/TZ`, and `clock_tick.sh`, run by cron every minute, puts the rabbit to sleep and wakes it at those times without the app server. The app server sends a zone and wake-up times only when its settings have them; `run` no longer needs `timezone`, and the console can leave both to the rabbit.
- A console for the app server at `http://<server>:8080/admin`: the rabbit's connection and messages, the applications' instances with tags learned from the nose and their words, the schedules, the language and the time zone, a speech test, the last recognition, the token and a backup of the settings. It saves the settings file atomically (with a `.bak` copy) and sends the rabbit only what changed. It answers this computer, or another one with the token. Standard library only.
- A Settings section on the web page: the Wi-Fi, a fixed address, the name, the language, the servers, the token, the web password and telnet, without the USB key. The rabbit checks the values with the key's own `applysettings.sh` (new modes `--check-pending` and `--pending`), keeps them, and applies them as root at the next start (`linuxrc`). A new Wi-Fi network is tried for 2 minutes and the old one comes back when it fails. The section can save the form as a `lapinlibre.txt` without secrets, and fill it from one. New endpoints: `lapinlibre/settings` and `lapinlibre/settings_apply`.
- A volume for everything the rabbit plays. The web page's Sound section has a slider, and the API has `volume` and `volume_set?level=0..100`. The level is set on the codec through the new `/usr/karotz/bin/volume` tool, kept on the flash and set again at each start. mdev now gives `/dev/mixer` to the group `web`.
- The app server can require a token: `"token"` in its settings file, and `SERVER_TOKEN=` in `lapinlibre.txt` (the controller's platform password). With it, the server refuses a rabbit whose password isn't the token, and only that rabbit, or a client that gives the token (`X-LapinLibre-Token`, `Authorization: Bearer` or `?token=`), may use the HTTP port, the speech server and the speech-recognition server. `app_server.py --make-token` makes one.
- The test speech-recognition server can recognise what is said (`asr_server.py --answer recognise`, `app_server.py --asr-answer recognise`): Parakeet TDT 0.6B v3 on the CPU, through sherpa-onnx (a new package of `tools/app-server`), in 25 European languages, with Silero VAD to find the end of the speech. It answers the grammar's alternative closest to what was said, or that nothing matched, or that nobody spoke. On the rabbit, a long press and "hello" starts the Hello application. `asr_server.py --fetch` gets the model files (about 640 MB).
- The rabbit's recognition audio is now documented as it is: mu-law at 8000 samples a second (voice-daemon reads 16 kHz and sends every second byte), not 16 kHz.
- The speech server streams a long text sentence by sentence: the rabbit starts to speak once the first sentence is made, instead of after the whole text. voice-daemon passes the speech to madplay as it arrives.
- A long press interrupts the rabbit: whatever it says stops at once, also in an application (which still gets `LONG_START`).
- `voice.conf` `[asr] gain` amplifies the microphone for recognition, in dB (-12 to 24, default 0).
- `karotz.conf` `asr_ears` (`<left>,<right>`) gives the ears a pose while the rabbit listens after a long press. Off by default: the microphone hears the ear motors.

## v0.2.0 (2026-10-28)

### Fixed

- A tag whose action is an `https://` URL now works. The tag listener's curl checks certificates, but the system had no CA certificates, so every such request failed.
- A tag laid on the nose gets the same feedback whether or not the app server is reachable, and only once. Before, the light, sound and ear move came from the controller, which reacts only once logged in to its app server: without it, a tag with an action got only a short green flash before its action, and an unknown tag got nothing at all; with it, a tag from the web page got the controller's reaction and the tag listener's flash at the same time.
- Stopping a sound no longer logs the warning "player not exited properly: bug". The multimedia daemon stops the player by ending it, and it took that end for a fault.
- Learning a new tag from the web page no longer makes the rabbit say it doesn't recognise the object.
- The voice daemon answers other requests while it connects to a speech recognition server. It used to wait for the connection inside the call that started recognition, so a server that didn't answer held up speech and every other call for up to 5 s per server. Stopping recognition during the connection now ends the session.

### Added

- The tag listener gives every tag's feedback, in the rabbit's language. The nose turns red as soon as a tag is read (about 0.2 to 0.4 s after it on a rabbit; a speech action then starts about 2.5 to 3 s after the tag). A tag with an action, or an application's tag, then plays a tone before its action or application. A tag learned on the web page but without an action plays the error sound and "I know this object, but it hasn't been given an action yet". An unknown tag plays the error sound and "I don't recognise this object". Nothing shows or plays while the rabbit sleeps or an application has control. The new phrase is in English, French, German and Spanish; other languages use the English one.
- The device test application also takes a photo directly and streams video for 5 s, then stops it. The device test procedure in `docs/app-server.md` ends by removing the application from the rabbit.

### Changed

- The controller no longer reacts to a tag itself: no orange and green pulses, no `notify.mp3`, no "tag unknown" sound and no ear move. It still passes the tag to an interactive application and to the app server. The tag listener starts an application's tag through two new controller methods, `has_tag_app` and `start_tag_app`.
- One error sound for the whole system: the install's error sound is now `error.mp3`, on the stick and in `/usr/karotz/sounds`.
- The notification tone and the camera's shutter are WAV files: `notify.wav` (a tag about to run its action or application, a tag learned, the app server gone) and `shutter.wav`. The player is done with a WAV about half a second sooner than with an MP3, so what follows the sound comes sooner. `notify.mp3` and `shutter.mp3` are gone: an application that plays `notify.mp3` by its path should play `notify.wav`.
- Applications' HTTPS requests (`http` in karotzVM, and the `social` posts) now check the server's certificate against the CA certificates in `/etc/ssl/certs`, from the ca-certificates package. A request to a server whose certificate is self-signed, expired or for another name gets `"curl error"`, and the log says why. The check adds about 0.2 s of CPU per request on the rabbit; a whole request to a site such as example.com or github.com takes 0.7 to 2.6 s. An HTTPS request made before `ntpd` has set the clock after a boot waits for it, for up to 60 s. The checks can't be turned off.

## v0.1.1 (2026-10-26)

### Fixed

- The web page and the API no longer wait for the controller. The controller answers no one while it waits for its app server (up to 5 s at a time), so every status request and every action on the rabbit could stall for seconds. The tag listener now follows the controller's state from its signals and keeps it in RAM; a request asks the controller itself only when that state isn't known yet, and waits 1 s at most.
- `libpython2.4.so.1.0` is now stripped like the rest of the system. Python installed it read-only, so Buildroot's strip step skipped it silently.

### Changed

- A faster web page. On a rabbit, for a request from a computer on the network: `status` 1.09 s → 0.70 s, `lapinlibre/status` 0.94 s → 0.53 s, `voice_list` 0.45 s → 0.22 s. Taking a picture reaches the camera in 0.19 s instead of 0.58 s, so the shutter sounds about half a second after the click.
- LapinLibre's own programs are stripped in the image, and their code holds no build paths. The rabbit's `/usr` uses 45.5 MB instead of 58.4 MB, and `usr.tar.gz` is 16.6 MB instead of 21.2 MB.

### Added

- The camera gallery has a bin button on each picture, which deletes that picture and its thumbnail after a confirmation. The new endpoint is `lapinlibre/snapshot_delete?filename=`.

### Known issues

- When a new tag is learned from the web page, the rabbit still says it doesn't recognise the object the first time the tag is laid. The controller checks only the web API's tag store, which doesn't have the new tag yet.

## v0.1.0 (2026-10-25)

The first release.

- The whole system built from source: a GCC 14.3 and uClibc-ng toolchain, Buildroot for the libraries and tools, Linux 2.6.32 for the rabbit's board, V8 for applications, and the rabbit's own programs (the controller, the daemons, karotzVM) in C and C++.
- A USB key that installs the system on the rabbit, with the settings in `lapinlibre.txt` (Wi-Fi, a fixed address or DHCP, the name on the network, the web password, the SSH key, the language, the app server).
- A web page on the rabbit: status, LED, ears, sounds, speech, the camera and its gallery, RFID tags with actions, the USB stick, logs, SSH keys and restart.
- An HTTP API compatible with OpenKarotz's, so existing scripts and home-automation plugins can drive the rabbit, plus LapinLibre's own endpoints.
- An app server and a speech server to run on your own computer, for the rabbit's applications, speech and speech recognition.
- SSH with the key from `lapinlibre.txt`.
- Tests: behaviour scenarios and aggressive tests under qemu, the image tests, the app server tests, and tests for a real rabbit.
