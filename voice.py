"""Tap-to-talk web page for the booking flow. Runs on this machine only.

    python3 voice.py      then open http://localhost:8000
"""
import base64
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from cab import PLACES, Call, Sarvam, Store, search_map

HERE = Path(__file__).parent
PORT = 8000
MAX_AUDIO = 2_000_000  # about a minute of 16 kHz mono WAV


class Voice(Sarvam):
    def listen(self, wav, language="unknown"):
        """Return (words, language). "unknown" asks Saaras to detect it."""
        # No keyterms: Telugu hint words made Hindi speech come out as Telugu.
        result = self.client.speech_to_text.transcribe(
            file=("speech.wav", wav, "audio/wav"), model="saaras:v4", mode="codemix",
            language_code=language)
        return result.transcript.strip(), result.language_code

    def speak(self, text, language):
        return self.client.text_to_speech.convert(
            text=text, language_code=language, model="bulbul:v3").audios[0]


def understood(meaning):
    return any(meaning.get(k) for k in ("answer", "drop", "pickup", "riders", "vehicle", "cancel"))


class Session:
    def __init__(self, sarvam, store, search=search_map):
        self.sarvam, self.store, self.search, self.call = sarvam, store, search, None

    def reply(self, heard, english):
        language = self.store.language()
        text = self.sarvam.say(english, language)
        return {"heard": heard, "reply": text, "audio": self.sarvam.speak(text, language),
                "done": self.call.done}

    def start(self):
        self.call = Call(self.store, self.search)
        self.question = self.call.start()
        return self.reply("", self.question)

    def turn(self, wav):
        if not self.call:
            return self.start()
        language = self.store.language()
        heard, detected = self.sarvam.listen(wav)
        if detected != language:
            # South Indian languages share many words, so trust the registered one.
            heard, _ = self.sarvam.listen(wav, language)
        meaning = self.sarvam.understand(self.store, self.question, heard) if heard else {}
        if not understood(meaning):
            # Leave the booking where it is and ask the same question again.
            return self.reply(heard, "Sorry, I did not understand. " + self.question)
        # A finished call stays open for cancelling. Anything else begins a new trip.
        if self.call.done and not (meaning.get("cancel") or self.call.d.get("cancelling")):
            self.call = Call(self.store, self.search)
        self.question = self.call.hear(meaning)
        return self.reply(heard, self.question)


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
    if not store.language() or "home" not in PLACES:
        raise SystemExit('Register first: python3 cab.py --register te-IN "home area, city"')
    server = HTTPServer(("127.0.0.1", PORT), Handler)
    server.session = Session(Voice(), store)
    print("Open http://localhost:%d" % PORT)
    server.serve_forever()


if __name__ == "__main__":
    main()
