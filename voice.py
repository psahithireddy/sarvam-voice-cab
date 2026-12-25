"""Tap-to-talk web page for the booking flow. Runs on this machine only.

    python3 voice.py      then open http://localhost:8000
"""
import json
import os
import secrets
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from agent import Agent
from cab import Accounts, Call, Sarvam, search_map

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
    def __init__(self, sarvam, store, search=search_map, harness=True):
        self.sarvam, self.store, self.search, self.call = sarvam, store, search, None
        self.harness = harness  # False uses the fixed step flow

    def reply(self, heard, english):
        language = self.store.language()
        text = self.sarvam.say(english, language)
        return {"heard": heard, "reply": text, "audio": self.sarvam.speak(text, language),
                "done": self.call.done}

    def start(self):
        self.call = (Agent(self.sarvam, self.store, self.search) if self.harness
                     else Call(self.store, self.search))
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
        if self.harness and heard:
            self.question = self.call.hear(heard)
            return self.reply(heard, self.question)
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
    def send(self, status, body, kind="application/json", cookie=None):
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if cookie is not None:
            age = "" if cookie else "; Max-Age=0"
            self.send_header("Set-Cookie", "cab={}; HttpOnly; SameSite=Strict; Path=/{}".format(cookie, age))
        self.end_headers()
        self.wfile.write(body)

    def reply(self, status, data, cookie=None):
        self.send(status, json.dumps(data).encode(), cookie=cookie)

    def local(self):
        port = self.server.server_address[1]
        return self.headers.get("Host") in ("localhost:%d" % port, "127.0.0.1:%d" % port)

    def token(self):
        found = SimpleCookie(self.headers.get("Cookie", "")).get("cab")
        return found.value if found else None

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
            if self.path in ("/register", "/login"):
                return self.sign_in(json.loads(body))
            if self.path == "/logout":
                self.server.sessions.pop(self.token(), None)
                return self.reply(200, {}, cookie="")
            session = self.server.sessions.get(self.token())
            if not session:
                return self.reply(401, {"error": "Please sign in."})
            self.reply(200, session.start() if self.path == "/start" else session.turn(body))
        except Exception as error:
            print("Request failed:", type(error).__name__)
            self.send(500, b"{}")

    def sign_in(self, form):
        accounts, user, password = self.server.accounts, str(form.get("id", "")), str(form.get("password", ""))
        if self.path == "/register":
            try:
                store = accounts.register(user, password, form.get("language"), str(form.get("address", "")))
            except ValueError as error:
                return self.reply(400, {"error": str(error)})
        else:
            store = accounts.login(user, password)
            if not store:
                return self.reply(401, {"error": "Wrong ID or password."})
        token = secrets.token_urlsafe(32)
        self.server.sessions.pop(self.token(), None)
        harness = os.environ.get("CAB_FLOW") != "steps"
        self.server.sessions[token] = Session(self.server.sarvam, store, harness=harness)
        self.reply(200, {"id": user.strip().lower(), "language": store.language(),
                         "home": store.places["home"]["address"]}, cookie=token)


def serve(sarvam, accounts, port=PORT):
    server = HTTPServer(("127.0.0.1", port), Handler)
    server.sarvam, server.accounts, server.sessions = sarvam, accounts, {}
    return server


def main():
    server = serve(Voice(), Accounts())
    print("Open http://localhost:%d" % PORT)
    server.serve_forever()


if __name__ == "__main__":
    main()
