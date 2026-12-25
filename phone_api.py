"""What the Sarvam voice agent calls during a real phone call. Separate from the web app, so only
these actions are reachable from outside, and only with the secret token.

    python3 phone_api.py      listens on http://localhost:8002

The agent holds the conversation. This server still decides who is calling, which places and
fares exist, and whether a ride may be booked or cancelled.
"""
import hmac
import json
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer

from agent import Agent
from cab import HERE, Sarvam, env_key, search_map
from family import Accounts, phone

PORT = 8002
MAX_BODY = 20_000
UNKNOWN = "This number is not registered. Please ask your family to add it in the app."


class Phone:
    def __init__(self, sarvam, accounts, search=search_map):
        self.sarvam, self.accounts, self.search = sarvam, accounts, search
        self.calls = {}  # call id -> Agent

    def open(self, caller, call_id):
        """The Agent for this call, or None if the number is not registered."""
        found = self.accounts.find(caller)
        if not found:
            return None, None
        family, pid = found
        key = (pid, call_id or "")
        if key in self.calls:
            return self.calls[key], None
        store = self.accounts.store(pid)
        store.on_message = lambda body: self.accounts.notify(family, pid, body)
        self.accounts.notify(family, pid, "Called from {}.".format(phone(caller)))
        agent = self.calls[key] = Agent(self.sarvam, store, self.search)
        while len(self.calls) > 50:
            self.calls.pop(next(iter(self.calls)))
        return agent, {"name": self.accounts.parent_name(pid), "language": store.language(),
                       "say": agent.start(), "facts": agent.facts()}

    def handle(self, action, form):
        agent, opening = self.open(form.get("caller"), form.get("call_id"))
        if not agent:
            return {"known": False, "say": UNKNOWN}
        if action == "start":
            return dict(opening or {"say": "Where do you want to go?", "facts": agent.facts()}, known=True)
        if action not in ACTIONS:
            raise KeyError(action)
        reply = ACTIONS[action](self, agent, {k: v for k, v in form.items() if v not in ("", None)})
        agent.save()
        return reply

    def find_place(self, agent, form):
        words = str(form.get("words") or form["query"])
        args = {k: form[k] for k in ("query", "slot", "name", "generic", "days_ago_min", "days_ago_max")
                if k in form}
        agent.d["guess"] = None
        result = agent.run_tool("find_place", json.dumps(dict(args, words=words)), words)
        guess = agent.d["guess"]
        if not guess:  # certain (already recorded), not found, or bad arguments
            return {"say": result} if isinstance(result, str) else result
        options = [{"place_id": i, "name": agent.store.places[i]["name"],
                    "area": agent.store.places[i]["landmark"],
                    "km_from_home": round(agent.store.distance("home", i))} for i in guess["queue"]]
        return {"options": options,
                "next": "Offer the first by name and area. When they agree, call set_trip with its place_id."}

    def set_trip(self, agent, form):
        args = {k: form[k] for k in ("drop_id", "pickup_id", "riders", "vehicle") if k in form}
        return agent.run_tool("set_trip", json.dumps(args), "")

    def read_back(self, agent, form):
        result = agent.run_tool("read_back", "{}", "")
        if isinstance(result, str):
            return {"say": result, "next": "Say this exactly, then call book with what they answer."}
        return result

    def book(self, agent, form):
        d, heard = agent.d, str(form.get("heard", ""))
        if d["pending"] != "book" or d["quoted"] != agent.trip():
            return {"booked": False, "next": "Call read_back first and wait for their answer."}
        meaning = self.sarvam.understand(agent.store, "Should I book it?", heard)
        changed = (meaning.get("drop") or meaning.get("pickup") or meaning.get("cancel")
                   or (meaning.get("riders") and int(meaning["riders"]) != d["riders"])
                   or (meaning.get("vehicle") and meaning["vehicle"] != d["vehicle"]))
        if meaning.get("answer") != "yes" or changed:
            return {"booked": False, "next": "That was not a clear yes. Ask again, or change the trip."}
        return {"booked": True, "say": agent.book()}

    def cancel(self, agent, form):
        if agent.d["pending"] != "cancel":
            return {"say": agent.cancel(), "next": "If this asks them to confirm, call cancel again with their answer."}
        answer = self.sarvam.understand(agent.store, "Do you want to cancel the ride?",
                                        str(form.get("heard", ""))).get("answer")
        if answer in ("yes", "no"):
            agent.d["pending"] = None
        return {"say": agent.helper().cancel_ride(answer)}

    def tell_family(self, agent, form):
        agent.store.message(str(form["message"])[:300])
        return {"sent": True}


ACTIONS = {"find_place": Phone.find_place, "set_trip": Phone.set_trip, "read_back": Phone.read_back,
           "book": Phone.book, "cancel": Phone.cancel, "tell_family": Phone.tell_family}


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
            self.reply(200, self.server.phone.handle(self.path.strip("/"), form))
        except (KeyError, ValueError, TypeError, AttributeError):
            self.reply(400, {"error": "Bad request."})
        except Exception as error:
            print("Request failed:", type(error).__name__)
            self.reply(500, {"error": "Something went wrong."})


def serve(phone_line, token, port=PORT):
    server = HTTPServer(("127.0.0.1", port), Handler)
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
