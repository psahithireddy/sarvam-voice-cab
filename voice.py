"""Tap-to-talk web page for the booking flow. Runs on this machine only.

    python3 voice.py      then open http://localhost:8000
"""
import base64
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from cab import LANGUAGES, Call, Sarvam, Store, search_map

HERE = Path(__file__).parent
PORT = 8000
MAX_AUDIO = 2_000_000  # about a minute of 16 kHz mono WAV


class Voice(Sarvam):
    def listen(self, wav):
        """Return (words, detected language)."""
        # No keyterms: Telugu hint words made Hindi speech come out as Telugu.
        result = self.client.speech_to_text.transcribe(
            file=("speech.wav", wav, "audio/wav"), model="saaras:v4", mode="codemix",
            language_code="unknown")
        return result.transcript.strip(), result.language_code

    def speak(self, text, language):
        return self.client.text_to_speech.convert(
            text=text, language_code=language, model="bulbul:v3").audios[0]


def next_language(current, detected, heard):
    """Follow the parent's language, but not on a one or two word answer like "auto"."""
    if detected in LANGUAGES and len(heard.split()) >= 3:
        return detected
    return current


class Session:
    def __init__(self, sarvam, store, search=search_map):
        self.sarvam, self.store, self.search, self.call = sarvam, store, search, None

    def reply(self, heard, english):
        language = self.language
        self.question = english
        text = self.sarvam.say(english, language)
        return {"heard": heard, "reply": text, "audio": self.sarvam.speak(text, language),
                "done": self.call.done}

    def start(self):
        self.call = Call(self.store, self.search)
        self.language = self.store.language()  # until we hear the parent speak
        return self.reply("", self.call.start())

    def turn(self, wav):
        if not self.call or self.call.done:
            return self.start()
        heard, detected = self.sarvam.listen(wav)
        self.language = next_language(self.language, detected, heard)
        if not heard:
            return self.reply("", self.question)
        meaning = self.sarvam.understand(self.store, self.question, heard)
        return self.reply(heard, self.call.hear(meaning))


class Handler(BaseHTTPRequestHandler):
    def send(self, status, body, kind="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def local(self):
        return self.headers.get("Host") in ("localhost:%d" % PORT, "127.0.0.1:%d" % PORT)

    def do_GET(self):
        if self.path != "/" or not self.local():
            return self.send(404, b"{}")
        self.send(200, (HERE / "voice.html").read_bytes(), "text/html")

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        # The custom header stops other websites from posting to this server.
        if not self.local() or self.headers.get("X-Cab") != "1" or size > MAX_AUDIO:
            return self.send(403, b"{}")
        body = self.rfile.read(size)
        try:
            session = self.server.session
            result = session.start() if self.path == "/start" else session.turn(body)
            self.send(200, json.dumps(result).encode())
        except Exception as error:
            print("Request failed:", type(error).__name__)
            self.send(500, b"{}")


def main():
    store = Store()
    if not store.language():
        raise SystemExit("Register the parent's language first: python3 cab.py --register te-IN")
    server = HTTPServer(("127.0.0.1", PORT), Handler)
    server.session = Session(Voice(), store)
    print("Open http://localhost:%d" % PORT)
    server.serve_forever()


if __name__ == "__main__":
    main()
