# SPDX-License-Identifier: MIT
"""tools/app-server/tts_server.py's streaming: a text is cut into pieces at its sentences, each piece
is sent as soon as it is synthesised (the first one before the next ones are made), a failure after
the first piece ends the answer early, and the whole MP3 is kept for the next time. The engine is a
fake that takes its time and the MP3 encoder is left out, so no speech engine or encoder is needed:

    python3 -I -B tests/app_server/test_tts_server.py
"""

import http.client
import sys
import threading
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "app-server"))
import tts_server  # noqa: E402

PIECE_S = 0.4  # how long the fake engine takes for each piece


class FakeEngine:
    def __init__(self, fail_on=None):
        self.calls, self.fail_on = [], fail_on

    def __call__(self, text, lang):
        self.calls.append(text)
        time.sleep(PIECE_S)
        if self.fail_on is not None and self.fail_on in text:
            raise RuntimeError("the fake engine failed")
        return f"[{text}]".encode(), "fake"


class PiecesTest(unittest.TestCase):
    def test_cut_at_sentences(self):
        text = ("Bonjour, je suis le lapin et je vais bien aujourd'hui. Il fait très beau dehors, le soleil brille! "
                "Veux-tu que je mette de la musique pour toi?")
        self.assertEqual(tts_server.pieces(text), [
            "Bonjour, je suis le lapin et je vais bien aujourd'hui.",
            "Il fait très beau dehors, le soleil brille!",
            "Veux-tu que je mette de la musique pour toi?"])

    def test_short_sentences_go_with_the_next(self):
        self.assertEqual(tts_server.pieces("Oui. M. Dupont est passé ce matin vers dix heures. Voilà."),
                         ["Oui. M. Dupont est passé ce matin vers dix heures.", "Voilà."])

    def test_one_piece(self):
        self.assertEqual(tts_server.pieces("hello"), ["hello"])
        self.assertEqual(tts_server.pieces("  "), ["  "])


class StreamTest(unittest.TestCase):
    TEXT = ("This is the first sentence of the answer, long enough. This is the second sentence of the "
            "answer, long enough. And this is the third and last sentence of it.")

    def setUp(self):
        self.encoder = tts_server.to_mp3
        tts_server.to_mp3 = lambda wav: wav  # the fake engine's bytes, as they are

    def tearDown(self):
        tts_server.to_mp3 = self.encoder

    def serve(self, engine):
        tts_server.Handler.speech = tts_server.Speech(engine)
        server = tts_server.ThreadingHTTPServer(("127.0.0.1", 0), tts_server.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def post(self, port, text):
        """(status, [(seconds after the POST, bytes)] as the answer's bytes arrive)."""
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        body = f'<s><break time="200ms" />{text}<break time="150ms" /></s>'.encode()
        started = time.monotonic()
        conn.request("POST", "/en", body)
        reply = conn.getresponse()
        arrived = []
        while True:
            data = reply.read1(65536) if reply.status == 200 else reply.read()
            if not data:
                break
            arrived.append((time.monotonic() - started, data))
            if reply.status != 200:
                break
        conn.close()
        return reply.status, reply.getheader("Content-Length"), arrived

    def test_the_first_piece_comes_before_the_rest_is_made(self):
        engine = FakeEngine()
        status, length, arrived = self.post(self.serve(engine), self.TEXT)
        self.assertEqual((status, length), (200, None))
        self.assertEqual(len(engine.calls), 3)
        self.assertEqual(b"".join(d for _, d in arrived), b"".join(f"[{p}]".encode() for p in engine.calls))
        # The first bytes after one piece's synthesis, the last after all three.
        self.assertLess(arrived[0][0], 2 * PIECE_S)
        self.assertGreater(arrived[-1][0], 3 * PIECE_S - 0.05)

    def test_asked_again_it_comes_from_the_cache(self):
        engine = FakeEngine()
        port = self.serve(engine)
        _, _, first = self.post(port, self.TEXT)
        _, _, again = self.post(port, self.TEXT)
        self.assertEqual(len(engine.calls), 3)
        self.assertEqual(b"".join(d for _, d in again), b"".join(d for _, d in first))
        self.assertLess(again[-1][0], PIECE_S)

    def test_a_failure_after_the_first_piece_ends_the_answer(self):
        engine = FakeEngine(fail_on="second")
        status, _, arrived = self.post(self.serve(engine), self.TEXT)
        self.assertEqual(status, 200)
        self.assertEqual(b"".join(d for _, d in arrived), f"[{engine.calls[0]}]".encode())
        self.assertEqual(len(engine.calls), 2)  # nothing after the failed piece
        self.assertEqual(tts_server.Handler.speech.cache, {})  # a partial answer isn't kept

    def test_the_first_piece_failing_is_an_error(self):
        status, _, _ = self.post(self.serve(FakeEngine(fail_on="first")), self.TEXT)
        self.assertEqual(status, 500)

    def test_a_client_that_allow_refuses_gets_401(self):
        # app_server.py's token: allow(address, headers, query) decides; the path keeps the language.
        seen = []

        def allow(address, headers, query):
            seen.append((address, query))
            return query == "token=good"
        tts_server.Handler.allow = staticmethod(allow)
        self.addCleanup(setattr, tts_server.Handler, "allow", None)
        engine = FakeEngine()
        port = self.serve(engine)
        status, _, _ = self.post(port, self.TEXT)
        self.assertEqual(status, 401)
        self.assertEqual(engine.calls, [])
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("POST", "/fr?token=good", b"<s>Bonjour.</s>")
        reply = conn.getresponse()
        reply.read()
        conn.close()
        self.assertEqual(reply.status, 200)
        self.assertEqual(seen, [("127.0.0.1", ""), ("127.0.0.1", "token=good")])


if __name__ == "__main__":
    unittest.main()
