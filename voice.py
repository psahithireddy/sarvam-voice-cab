"""Tap-to-talk web page for the booking flow.

    python3 voice.py      then open http://localhost:8000

It answers this machine only, unless a public host name is set (Render sets
RENDER_EXTERNAL_HOSTNAME; elsewhere use CAB_PUBLIC_HOST). Then it listens for the
internet, marks the sign-in cookie HTTPS-only and caps how much Sarvam is used a day.
"""
import datetime as dt
import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.request
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agent import Agent, again
from cab import Call, Sarvam, env_key, fare, ride_codes, say_to, search_map
from family import Accounts, address_at, find_home, phone
from phone_api import MAX_BODY, Phone

HERE = Path(__file__).parent
PORT = 8000
BUSY = "Today's limit for calls is used up. Please try again tomorrow."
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
    return any(meaning.get(k) for k in ("answer", "drop", "pickup", "riders", "vehicle", "cancel", "ride_question"))


class Session:
    def __init__(self, sarvam, store, search=search_map, harness=True):
        self.sarvam, self.store, self.search, self.call = sarvam, store, search, None
        self.harness = harness  # False uses the fixed step flow

    def reply(self, heard, english):
        language = self.store.language()
        text = say_to(self.sarvam, english, language, self.store.name)
        return {"heard": heard, "reply": text, "audio": self.sarvam.speak(text, language),
                "done": self.call.done, "ride": self.ride()}

    def rides(self):
        """Rides that are booked now (cancelled ones are gone), newest first."""
        return self.store.run("SELECT draft_id, src, dst, riders, vehicle FROM rides "
                              "JOIN bookings USING(draft_id) ORDER BY bookings.rowid DESC")

    def ride(self):
        """The ride booked on this call, for the green card. The words come from the store, not the model."""
        for draft, src, dst, riders, vehicle in self.rides():
            if draft not in self.earlier:
                name = lambda p: self.store.places.get(p, {}).get("name", p)
                car, otp = ride_codes(draft)
                return {"id": draft, "from": name(src), "to": name(dst), "riders": riders, "vehicle": vehicle,
                        "car": car, "otp": otp, "fare": fare(self.store, vehicle, src, dst)}
        return None

    def start(self):
        self.call = (Agent(self.sarvam, self.store, self.search) if self.harness
                     else Call(self.store, self.search))
        self.question = self.call.start()
        self.earlier = {row[0] for row in self.rides()}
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
            return self.reply(heard, again(self.question))
        # A finished call stays open for cancelling. Anything else begins a new trip.
        if self.call.done and not (meaning.get("cancel") or self.call.d.get("cancelling")):
            self.call = Call(self.store, self.search)
        self.question = self.call.hear(meaning)
        return self.reply(heard, self.question)


class Allowance:
    """How many spoken turns a day, in all and per family. Each one costs Sarvam credits."""

    def __init__(self, total, family):
        self.total, self.family, self.day, self.used = total, family, None, {}
        self.lock = threading.Lock()

    def take(self, family):
        with self.lock:
            if self.day != dt.date.today():
                self.day, self.used = dt.date.today(), {}
            if sum(self.used.values()) >= self.total or self.used.get(family, 0) >= self.family:
                return False
            self.used[family] = self.used.get(family, 0) + 1
            return True


# A ready-made family for trying the app without signing up. The people and numbers are made up.
DEMO_PEOPLE = (("Nani", "Grandmother", "hi-IN"),
               ("Joseph", "Grandfather", "en-IN"))
DEMO_HOME = {"address": "Koramangala, Bengaluru", "pin": [12.9352, 77.6245]}
DEMO_DOCTOR = {"id": "doctor", "name": "St. John's Medical College Hospital", "landmark": "Sarjapur Road",
               "lat": 12.9293, "lon": 77.6190, "category": "hospital"}
MAX_DEMOS = 300  # families made this way since the server started


def demo_family(accounts):
    """A fresh family for one visitor, so nobody sees what another visitor did."""
    family = accounts.register("demo-" + secrets.token_hex(6), secrets.token_urlsafe(24), "Demo")
    last_week = str(dt.datetime.now() - dt.timedelta(days=6))
    for name, relation, language in DEMO_PEOPLE:
        while True:
            number = "90000%05d" % secrets.randbelow(100000)
            if not accounts.caller(family, number):
                try:
                    pid = accounts.save_parent(family, dict(DEMO_HOME, name=name, relation=relation,
                                                            language=language, phones=[number]))
                    break
                except ValueError as error:  # the number belongs to another family
                    if "already registered" not in str(error):
                        raise
        store = accounts.store(pid)
        store.add_place(dict(DEMO_DOCTOR))
        visit = secrets.token_hex(16)
        store.run("INSERT INTO bookings VALUES(?,?,?)", visit, "Ride booked.", last_week)
        store.run("INSERT INTO rides VALUES(?,?,?,?,?,?)", visit, "home", DEMO_DOCTOR["id"], 1, "auto", last_week)
        store.db.close()
    return family


def keep_awake(host, every=600):
    """The free host sleeps after 15 idle minutes, losing accounts and answering slowly. Visit ourselves."""
    while True:
        time.sleep(every)
        try:
            urllib.request.urlopen("https://{}/".format(host), timeout=30).close()
        except OSError as error:
            print("Keep-awake ping failed:", type(error).__name__)


class Handler(BaseHTTPRequestHandler):
    timeout = 60  # drop a connection that stops sending

    def send(self, status, body, kind="application/json", cookie=None):
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if cookie is not None:
            age = "" if cookie else "; Max-Age=0"
            if self.server.public:
                age += "; Secure"
            self.send_header("Set-Cookie", "cab={}; HttpOnly; SameSite=Strict; Path=/{}".format(cookie, age))
        self.end_headers()
        self.wfile.write(body)

    def reply(self, status, data, cookie=None):
        self.send(status, json.dumps(data).encode(), cookie=cookie)

    def known_host(self):
        """Only our own names, so another site's name cannot be pointed at this server."""
        port = self.server.server_address[1]
        names = ("localhost:%d" % port, "127.0.0.1:%d" % port, self.server.public)
        return self.headers.get("Host") in [n for n in names if n]

    def token(self):
        found = SimpleCookie(self.headers.get("Cookie", "")).get("cab")
        return found.value if found else None

    def do_GET(self):
        # A tracking link works without signing in, so the family can pass it on.
        link = re.fullmatch(r"/ride/([0-9a-f]{32})(\.json)?", self.path)
        if not self.known_host() or not (self.path == "/" or link):
            return self.send(404, b"{}")
        if not link:
            return self.send(200, (HERE / "voice.html").read_bytes(), "text/html")
        if not link.group(2):
            return self.send(200, (HERE / "ride.html").read_bytes(), "text/html")
        with self.server.lock:
            ride = self.server.accounts.shared(link.group(1))
        self.reply(200 if ride else 404, ride or {})

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        if self.path in ("/phone/start", "/phone/hear"):
            return self.phone_call(size)
        # The custom header stops other websites from posting to this server.
        if not self.known_host() or self.headers.get("X-Cab") != "1" or not 0 <= size <= MAX_AUDIO:
            return self.send(403, b"{}")
        body = self.rfile.read(size)
        try:
            if self.path in ("/register", "/login", "/demo"):
                with self.server.lock:
                    return self.sign_in(json.loads(body))
            if self.path == "/logout":
                self.server.sessions.pop(self.token(), None)
                return self.reply(200, {}, cookie="")
            signed = self.server.sessions.get(self.token())
            if not signed:
                return self.reply(401, {"error": "Please sign in."})
            if self.path in ("/start", "/turn"):
                call = signed["call"]
                if not call:
                    return self.reply(400, {"error": "Enter the caller's number first."})
                if self.server.allowance and not self.server.allowance.take(signed["family"]):
                    return self.reply(429, {"error": "Today's demo limit is used up. Please try again tomorrow."})
                # Calls run side by side; turns within one call take their turn.
                with signed["lock"]:
                    data = call.start() if self.path == "/start" else call.turn(body)
                return self.reply(200, data)
            form = json.loads(body or b"{}")
            if self.path == "/place":  # outside the lock: the map service can be slow
                if form.get("at"):  # the pin was moved: what is the address there?
                    return self.reply(200, {"address": address_at(float(form["at"][0]), float(form["at"][1]))})
                row = find_home(str(form.get("address", "")).strip()[:200])
                return self.reply(200, {"at": [float(row["lat"]), float(row["lon"])], "found": row["display_name"]})
            with self.server.lock:
                self.manage(signed, form)
        except ValueError as error:  # a message written to be shown
            self.reply(400, {"error": str(error)})
        except Exception as error:
            print("Request failed:", type(error).__name__)
            self.send(500, b"{}")

    def phone_call(self, size):
        """What the voice agent asks during a real call. Its secret stands in for a sign-in."""
        server = self.server
        given = self.headers.get("Authorization", "").encode()
        if not (server.phone and self.known_host()
                and hmac.compare_digest(given, "Bearer {}".format(server.token).encode())):
            return self.reply(401, {"error": "Not allowed."})
        if not 0 < size <= MAX_BODY:
            return self.reply(400, {"error": "Bad request."})
        try:
            form = json.loads(self.rfile.read(size))
            if self.path == "/phone/start":
                return self.reply(200, server.phone.start(form))
            if server.phone_allowance and not server.phone_allowance.take(str(form.get("caller"))):
                return self.reply(200, {"known": True, "say": BUSY})
            self.reply(200, server.phone.hear(form))
        except (KeyError, ValueError, TypeError, AttributeError):
            self.reply(400, {"error": "Bad request."})
        except Exception as error:
            print("Request failed:", type(error).__name__)
            self.reply(500, {"error": "Something went wrong."})

    def overview(self, family):
        return dict(self.server.accounts.overview(family), line=self.server.line, maps=self.server.maps)

    def manage(self, signed, form):
        accounts, family = self.server.accounts, signed["family"]
        if self.path == "/call":
            return self.incoming(signed, str(form.get("number", "")))
        if self.path == "/parent/save":
            accounts.save_parent(family, form)
            signed["call"] = None  # their details changed, so any open call is stale
        elif self.path == "/parent/delete":
            accounts.delete_parent(family, form.get("pid"))
            signed["call"] = None
        elif self.path == "/demo/phone" and family.startswith("demo-"):
            number, pid = phone(form.get("number")), accounts.owns(family, form.get("pid"))
            if len(number) != 10:
                raise ValueError("Enter your 10-digit mobile number.")
            # An earlier demo visit may still hold this number. Family accounts keep theirs.
            accounts.run("DELETE FROM phones WHERE number=? AND pid IN "
                         "(SELECT pid FROM parents WHERE family LIKE 'demo-%')", number)
            if accounts.run("SELECT 1 FROM phones WHERE number=?", number):
                raise ValueError("That number is already registered to a family account.")
            accounts.run("INSERT INTO phones VALUES(?,?)", number, pid)
            signed["call"] = None
        elif self.path == "/watcher/save":
            accounts.save_watcher(family, form)
        elif self.path == "/watcher/delete":
            accounts.delete_watcher(family, form.get("number"))
        elif self.path == "/history":
            return self.reply(200, {"events": accounts.events(family, form.get("pid"))})
        elif self.path != "/family":
            return self.send(404, b"{}")
        self.reply(200, self.overview(family))

    def incoming(self, signed, number):
        """Stands in for a phone line: recognise the parent by the number that is calling."""
        accounts, family = self.server.accounts, signed["family"]
        pid = accounts.caller(family, number)
        signed["call"] = None
        if not pid:
            return self.reply(404, {"error": "This number is not registered. Add it under Family."})
        store = accounts.store(pid)
        def tell(body, lock=self.server.lock):
            with lock:
                accounts.notify(family, pid, body)
        store.on_message = tell
        accounts.notify(family, pid, "Called from {}.".format(phone(number)))
        harness = os.environ.get("CAB_FLOW") != "steps"
        signed["call"] = Session(self.server.sarvam, store, harness=harness)
        self.reply(200, {"name": accounts.parent_name(pid), "language": store.language()})

    def sign_in(self, form):
        accounts, user, password = self.server.accounts, str(form.get("id", "")), str(form.get("password", ""))
        if self.path == "/demo":
            if self.server.demos >= MAX_DEMOS:
                raise ValueError("The demo is full for now. Please create a family account instead.")
            self.server.demos += 1
            family = demo_family(accounts)
        elif self.path == "/register":
            name = str(form.get("name", "")).strip()
            if not name:
                raise ValueError("Enter your name.")
            if user.strip().lower().startswith("demo-"):  # kept for the throwaway demo families
                raise ValueError("IDs starting with demo- are reserved. Choose another.")
            family = accounts.register(user, password, name)
        else:
            family = accounts.login(user, password)
            if not family:
                return self.reply(401, {"error": "Wrong ID or password."})
        token = secrets.token_urlsafe(32)
        self.server.sessions.pop(self.token(), None)
        self.server.sessions[token] = {"family": family, "call": None, "lock": threading.Lock()}
        self.reply(200, self.overview(family), cookie=token)


def serve(sarvam, accounts, port=PORT, public=None, allowance=None, token=None, phone_allowance=None, line="", maps=""):
    server = ThreadingHTTPServer(("0.0.0.0" if public else "127.0.0.1", port), Handler)
    server.sarvam, server.accounts, server.sessions = sarvam, accounts, {}
    server.demos = 0
    server.public, server.allowance, server.lock = public, allowance, threading.RLock()
    # Real phone calls, sharing these accounts. Off unless the voice agent's secret is set.
    server.token, server.phone_allowance = token, phone_allowance
    server.line = line  # the number to dial, shown to signed-in families; never kept in the code
    server.maps = maps  # a Google key meant for web pages: limit it to this site in Google Cloud
    server.phone = Phone(sarvam, accounts) if token else None
    return server


def main():
    public = os.environ.get("CAB_PUBLIC_HOST") or os.environ.get("RENDER_EXTERNAL_HOSTNAME")
    port = int(os.environ.get("PORT", PORT))
    allowance = public and Allowance(int(os.environ.get("CAB_DAILY_TURNS", 200)),
                                     int(os.environ.get("CAB_FAMILY_TURNS", 50)))
    calls = public and Allowance(int(os.environ.get("CAB_PHONE_TURNS", 300)),
                                 int(os.environ.get("CAB_CALLER_TURNS", 80)))
    token = os.environ.get("AGENT_TOKEN") if public else None
    server = serve(Voice(), Accounts(), port, public, allowance, token, calls,
                   env_key("CAB_PHONE_NUMBER") or "", env_key("GOOGLE_MAPS_BROWSER_KEY") or "")
    if public:
        threading.Thread(target=keep_awake, args=(public,), daemon=True).start()
    print("Open " + ("https://" + public if public else "http://localhost:%d" % port))
    server.serve_forever()


if __name__ == "__main__":
    main()
