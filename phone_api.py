"""What the Sarvam voice agent calls during a real phone call. Separate from the web app, so only
these actions are reachable from outside, and only with the secret token.

    python3 phone_api.py      listens on http://localhost:8002

The voice agent only passes on what the caller said and speaks the reply. The conversation is run
by the same harness as the web app, so saved places, nicknames and booking checks all apply.
"""
import hmac
import json
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agent import FIRST_QUESTION, INTRO, SORRY, Agent
from cab import CANCEL_WORDS, HERE, Sarvam, env_key, norm, say_to, search_map
from family import Accounts, phone

PORT = 8002
MAX_BODY = 20_000
MAX_SAID = 500
REPEAT_SECONDS = 4  # the same words again this soon are a resend, not a new turn
SETTLE_SECONDS = 1.5  # wait this long in case a longer version of the sentence follows
NAMES = {"te-IN": "Telugu", "hi-IN": "Hindi", "en-IN": "English", "ta-IN": "Tamil", "kn-IN": "Kannada",
         "ml-IN": "Malayalam", "mr-IN": "Marathi", "bn-IN": "Bengali", "gu-IN": "Gujarati", "pa-IN": "Punjabi",
         "od-IN": "Odia"}
HELLO = INTRO + FIRST_QUESTION
CALL_SECONDS = 300  # calls cost credits, so a long one is wrapped up
TIME_UP = "We have reached five minutes, so please end the call now. You can call again any time. Bye."
UNKNOWN = "This number is not registered. Please ask your family to add it in the app."


def extends(longer, shorter):
    """True if longer is the same sentence as shorter, perhaps with more on the end."""
    plain = lambda said: " ".join(re.sub("[\u0964\u0965]", " ", norm(said)).split())  # and Hindi full stops
    return plain(longer).startswith(plain(shorter))


class Phone:
    def __init__(self, sarvam, accounts, search=search_map, settle=SETTLE_SECONDS):
        self.sarvam, self.accounts, self.search, self.settle = sarvam, accounts, search, settle
        self.calls = {}  # call id -> Agent
        self.turns = {}  # (caller, call id) -> the requests seen on that call
        self.greeted = set()  # callers already greeted by name as their call started
        self.ready = threading.Condition()  # also means only one turn is worked on at a time

    def start(self, form):
        """Who is calling, asked before the agent speaks, so it can open in their language."""
        try:
            found = self.accounts.find(form.get("caller"))
        except ValueError:
            found = None
        if not found:
            return {"known": False, "language": "Hindi", "greeting": "Namaste. " + HELLO}
        store = self.accounts.store(found[1])
        code = store.language()
        english = "Namaste {}. {}".format(store.name, HELLO)
        greeting = say_to(self.sarvam, english, code, store.name)
        store.db.close()
        self.greeted.add(phone(form.get("caller")))
        return {"known": True, "language": NAMES.get(code, "Hindi"), "greeting": greeting}

    def open(self, caller, call_id):
        """Return (the Agent for this call, whether it is new), or (None, False) if unregistered."""
        try:
            found = self.accounts.find(caller)
        except ValueError:  # no number, or not one: a test send or a withheld caller
            found = None
        if not found:
            return None, False
        family, pid = found
        key = (pid, call_id or "")
        if key in self.calls:
            return self.calls[key], False
        store = self.accounts.store(pid)
        store.on_message = lambda body: self.accounts.notify(family, pid, body)
        self.accounts.notify(family, pid, "Called from {}.".format(phone(caller)))
        agent = self.calls[key] = Agent(self.sarvam, store, self.search)
        agent.opened = time.monotonic()
        while len(self.calls) > 50:
            self.calls.pop(next(iter(self.calls)))
        return agent, True

    def hear(self, form):
        """Sarvam can send a sentence in growing pieces, so only the longest one is acted on.

        Every earlier piece gets the same answer as the longest.
        """
        said = str(form.get("said") or "")
        with self.ready:
            turn = self.turns.setdefault((str(form.get("caller")), str(form.get("call_id"))),
                                         {"count": 0, "said": "", "done": 0, "answer": None})
            turn["count"] += 1
            mine, turn["said"] = turn["count"], said
            self.ready.notify_all()
            newer = self.ready.wait_for(lambda: turn["count"] != mine, self.settle)
            if newer and extends(turn["said"], said) and self.ready.wait_for(lambda: turn["done"] > mine, 25):
                print("skipped the shorter {!r}".format(said))
                return turn["answer"]
            turn["answer"], turn["done"] = self.take(form), mine
            self.ready.notify_all()
            return turn["answer"]

    def take(self, form):
        """One turn of the call: what the caller said goes in, the words to speak come out."""
        agent, new = self.open(form.get("caller"), form.get("call_id"))
        if not agent:
            return {"known": False, "say": UNKNOWN}
        # Without a call ID one memory serves every call from this phone, so it cannot be timed.
        if form.get("call_id") and time.monotonic() - agent.opened > CALL_SECONDS:
            return {"known": True, "say": say_to(self.sarvam, TIME_UP, agent.store.language(), agent.store.name)}
        said = str(form.get("said") or "").strip()[:MAX_SAID]
        last = getattr(agent, "answered", None)  # (said, answer, when)
        if last and last[0] == said and time.monotonic() - last[2] < REPEAT_SECONDS:
            print("repeat of {!r}".format(said))
            return last[1]
        waiting = False
        if new:
            # A cut call or a booked ride must be told to them before their words are acted on.
            agent.start()  # the caller has not heard this opening yet
            cancel = any(w in norm(said) for w in CANCEL_WORDS)
            meaning = {}
            if said and not cancel and (agent.must_tell or agent.d.get("offer")):
                meaning = self.sarvam.understand(agent.store, FIRST_QUESTION, said)
            asking = meaning.get("ride_question")  # about the booked ride, so answer it at once
            waiting = agent.must_tell and not cancel and not asking
            if not waiting and not asking and agent.d.get("offer"):
                # Offer the way back unless their first words already say where to go.
                waiting = not (cancel or meaning.get("drop") or meaning.get("pickup"))
                if not waiting:
                    agent.d.pop("offer")
        if said and not waiting:
            hello = new and phone(form.get("caller")) not in self.greeted
            english = agent.hear(said)
            if hello:  # their first words: greet, with no apology and not twice
                english = english.removeprefix(SORRY)
                if not english.startswith(agent.greeting()):
                    english = agent.greeting() + english
            self.greeted.discard(phone(form.get("caller")))
        else:
            english = agent.d["history"][-1]["content"]
            # A cut call or a recent ride opens with the greeting; they may have just heard it.
            if new and phone(form.get("caller")) in self.greeted:
                english = english.removeprefix(agent.greeting())
                self.greeted.discard(phone(form.get("caller")))
        answer = {"known": True, "say": say_to(self.sarvam, english, agent.store.language(), agent.store.name)}
        agent.answered = (said, answer, time.monotonic())
        print("said {!r} -> {!r}".format(said, answer["say"]))
        return answer


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        given = self.headers.get("Authorization", "").encode()
        if not hmac.compare_digest(given, "Bearer {}".format(self.server.token).encode()):
            return self.reply(401, {"error": "Not allowed."})
        size = int(self.headers.get("Content-Length") or 0)
        if not 0 < size <= MAX_BODY:
            return self.reply(400, {"error": "Bad request."})
        try:
            form = json.loads(self.rfile.read(size))
            actions = {"/hear": self.server.phone.hear, "/start": self.server.phone.start}
            if self.path not in actions:
                return self.reply(404, {"error": "No such action."})
            self.reply(200, actions[self.path](form))
        except (KeyError, ValueError, TypeError, AttributeError):
            self.reply(400, {"error": "Bad request."})
        except Exception as error:
            print("Request failed:", type(error).__name__)
            self.reply(500, {"error": "Something went wrong."})


def serve(phone_line, token, port=PORT):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.phone, server.token = phone_line, token
    return server


def token():
    """The secret the voice agent must send. Made once and kept in .env."""
    if not env_key("AGENT_TOKEN"):
        env_file = HERE / ".env"
        text = env_file.read_text() if env_file.exists() else ""
        gap = "" if not text or text.endswith("\n") else "\n"
        env_file.write_text("{}{}AGENT_TOKEN={}\n".format(text, gap, secrets.token_urlsafe(32)))
    return env_key("AGENT_TOKEN")


def main():
    server = serve(Phone(Sarvam(), Accounts()), token())
    print("Phone agent server on http://localhost:%d (token: AGENT_TOKEN in .env)" % PORT)
    server.serve_forever()


if __name__ == "__main__":
    main()
