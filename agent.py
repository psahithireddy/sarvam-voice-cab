"""Harness flow: every turn the model sees the whole call and uses tools.

The model talks and decides what to look up. Code still owns everything that matters:
places come from memory or the map, fares from code, a ride is booked only after the
code's own read-back gets a clean yes, and a cancel is confirmed aloud.
"""
import datetime as dt
import json
import re
import uuid
from collections import Counter

from cab import (CANCEL_WORDS, DRAFT_MINUTES, MAX_MISSES, VEHICLES, Call, fare, label, looser, norm,
                 resolve, ride_status, search_google, search_map, vehicle_said)

MAX_STEPS = 6  # model calls in one turn, so it can never loop
KEEP = 40  # messages of the call that are sent back each turn
INTRO = "I am your cab booking service. "
FIRST_QUESTION = "Would you like to book a cab to somewhere today?"
SORRY = "Sorry, I did not understand. "
YES_OR_NO = "Please say yes to book it, or no."
NO_PICKUP = ("I could not find that pickup place. Where should the cab come? "
             "Tell me a well-known place near you, like a metro station or a hospital.")

PROMPT = """You are on a phone call helping an elderly person book a cab. You see the whole call.
Always reply in short, simple English, even though they speak another language (it is translated for them): one or two sentences, one question at a time.
You remember nothing except what tools record. So BEFORE you reply, every time:
  they give a number of people -> set_trip(riders=...)
  they pick a vehicle -> set_trip(vehicle=...)
  they correct or change a saved place -> set_trip(drop_id=... or pickup_id=...)
  they agree to be picked up from home -> set_trip(pickup_id="home")
"yes" after you asked about a place or about home means: record it now, then ask for the next thing in still_needed.
First understand what they are telling or asking you, and answer that, before anything about the booking.
- If they describe a problem or a need, say you understand, work out what kind of place helps and search
  for that: knee or bone pain -> "orthopaedic hospital", tooth -> "dental clinic", eyes -> "eye hospital",
  medicines -> "pharmacy", want to pray -> "temple". Then suggest the place and ask if they want to go.
- You are not a doctor: do not diagnose or advise treatment. For chest pain, trouble breathing, a bad
  fall, fainting or heavy bleeding, first tell them to call 108 for an ambulance.
Use the tools. Never invent a place, fare, distance or time: use only tool results and the facts below.
- Look up every new destination or pickup with find_place, then record what they agreed with set_trip.
- find_place suggests one place at a time. Offer only that one, using its exact name.
- Never swap a place they named for a similar one. If it is not found, say so.
- Collect: destination, number of people, pickup (ask "Should we pick you up from your home?", naming the
  area in Home address), vehicle.
- They may not be at home. If they give another address, say where they are now or ask to change their
  address, that is the pickup for this ride only: find_place with slot "pickup", never as the destination.
- When all four are set, call read_back. Never say a ride is booked: only the system can book.
- If they want to book and the trip is known, call read_back so they can say yes. Never leave that to the family.
- Use tell_family only when you are completely unable to work out what they need.
- They may correct earlier answers, ask side questions or change their mind. Answer, then continue.
- If you are unsure what they meant, ask. Do not guess.
- "monna" (Telugu) means 1 to 5 days ago.
- Family notes describe this person: respect them in what you suggest.
- The usual vehicle is only a suggestion: ask, and record it only when they agree.
"""


def tool(tool_name, description, required=(), **properties):
    return {"type": "function", "function": {"name": tool_name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": list(required)}}}


TEXT, NUMBER = {"type": "string"}, {"type": "integer"}
TOOLS = [
    tool("find_place", "Search saved places and the map.", ["slot", "query", "words"],
         slot={"type": "string", "enum": ["drop", "pickup"]},
         query={"type": "string", "description": "English map search, such as 'eye hospital' or 'Charminar'"},
         words={"type": "string", "description": "the person's own words for the place, copied exactly"},
         name={"type": "string", "description": "proper name in English letters, only if they said one"},
         generic={"type": "boolean", "description": "true if the words only name a type of place"},
         days_ago_min=NUMBER, days_ago_max=NUMBER),
    tool("set_trip", "Record what the person has agreed to. Send only what changed.",
         drop_id=TEXT, pickup_id={"type": "string", "description": "a place id, or 'home'"},
         riders=NUMBER, vehicle={"type": "string", "enum": list(VEHICLES)}),
    tool("read_back", "Read the whole trip to them and ask whether to book."),
    tool("cancel_ride", "They want to cancel the trip or a booked ride."),
    tool("tell_family", "Leave a message for their family when you cannot help.", ["message"], message=TEXT),
]


def again(line):
    """The same line once more, after words that made no sense."""
    return SORRY + line.removeprefix(SORRY)


class Agent:
    def __init__(self, sarvam, store, search=search_map):
        self.sarvam, self.store, self.search = sarvam, store, search
        self.done = False
        self.avoided = set()  # vehicles the family's note rules out of suggestions
        self.must_tell = False  # the opening has news they must hear before anything else
        self.d = self.fresh([])

    def fresh(self, history):
        return {"id": uuid.uuid4().hex, "slots": {}, "riders": None, "vehicle": None, "pending": None,
                "quoted": None, "guess": None, "misses": 0, "found": {}, "history": history}

    def helper(self):
        """The step flow's booking, cancel and search code, working on this call's trip."""
        call = Call(self.store, self.search)
        call.d = self.d
        return call

    def start(self):
        self.read_notes()
        limit = str(dt.datetime.now() - dt.timedelta(minutes=DRAFT_MINUTES))
        saved = self.store.run("SELECT body FROM drafts WHERE updated>? ORDER BY updated DESC", limit)
        cut = next((d for d in (json.loads(b) for (b,) in saved) if "history" in d), None)
        ride = self.helper().last_ride()
        back = None if cut else self.way_back()
        self.must_tell = bool(cut or ride)
        if cut:
            self.d = cut
            self.d["pending"] = None  # read it back again before booking
            self.store.places.update(cut["found"])
            opening = "Your last call was cut. Shall we continue your trip?"
        else:
            opening = "You already have a ride. {} ".format(ride[1]) if ride else ""
            if back:
                self.d["offer"] = back
                opening += "Do you want a ride back from {} to {}, or to somewhere else?".format(
                    label(self.store, back["src"]), label(self.store, back["dst"]))
            else:
                opening += "Do you need another one?" if ride else FIRST_QUESTION
        opening = self.greeting() + opening
        self.d["history"].append({"role": "assistant", "content": opening})
        return opening

    # --- what is remembered about this person: all of it is only suggested ---

    def greeting(self):
        name = " " + self.store.name if self.store.name else ""
        return "Namaste{}. {}".format(name, INTRO)

    def read_notes(self):
        if not self.store.notes:
            return
        try:
            self.avoided = set(self.sarvam.avoid(self.store.notes))
        except Exception as error:  # the call goes on; the model still sees the note
            print("Could not read the family note:", type(error).__name__)

    def way_back(self):
        """The last day's ride reversed, unless it already ended at home."""
        since = str(dt.datetime.now() - dt.timedelta(hours=24))
        rows = self.store.run("SELECT src, dst, riders, vehicle FROM rides WHERE created>? "
                              "ORDER BY created DESC LIMIT 1", since)
        if not rows:
            return None
        src, dst, riders, vehicle = rows[0]
        if dst == "home" or src not in self.store.places or dst not in self.store.places:
            return None
        return {"src": dst, "dst": src, "riders": riders, "vehicle": vehicle}

    def vehicles(self, riders):
        """Vehicles to offer, cheapest first. If the note rules out all that fit, offer all."""
        fits = [v for v, spec in VEHICLES.items() if spec[0] >= riders]
        return [v for v in fits if v not in self.avoided] or fits

    def usual_vehicle(self):
        """The one they took most in their last five rides, the latest winning a tie."""
        rows = self.store.run("SELECT vehicle FROM rides ORDER BY created DESC LIMIT 5")
        return Counter(v for (v,) in rows).most_common(1)[0][0] if rows else None

    def suggest_vehicle(self):
        """A question offering the usual vehicle, if the vehicle is all that is left to ask."""
        state, usual = self.state(), self.usual_vehicle()
        if state["still_needed"] != ["vehicle"] or self.d.get("declined") or usual in self.avoided \
                or usual not in state.get("fares_rupees", {}):
            return None
        self.d["asked_vehicle"] = usual
        return "Last time you took {} {}. It is Rs {}. Shall we take that again?".format(
            "an" if usual == "auto" else "a", usual, state["fares_rupees"][usual])

    def hear(self, said):
        self.done, self.used = False, []  # used: this turn's tool calls and results
        self.suggested = None  # a place offered this turn, waiting for their yes
        reply = self.decide(said)
        history = self.d["history"] + [{"role": "user", "content": said}] + self.used
        history.append({"role": "assistant", "content": reply})
        history = history[-KEEP:]
        while history and history[0]["role"] == "tool":  # a result must follow its call
            history.pop(0)
        self.d["history"] = history
        self.save()
        return reply

    def save(self):
        """Keep an unfinished trip, so a cut call can be picked up again."""
        if self.d["slots"]:
            self.store.run("INSERT OR REPLACE INTO drafts VALUES(?,?,?)",
                           self.d["id"], json.dumps(self.d), str(dt.datetime.now()))
        else:
            self.store.run("DELETE FROM drafts WHERE id=?", self.d["id"])

    # --- confirmations are decided by code, not by the model ---

    def decide(self, said):
        d, pending = self.d, self.d["pending"]
        last = d["history"][-1]["content"] if d["history"] else ""
        meaning = self.sarvam.understand(self.store, last, said)
        answer = meaning.get("answer")
        heard = ("answer", "drop", "pickup", "riders", "vehicle", "cancel", "stop", "cheapest", "ride_question")
        verdict = self.sarvam.confirm(said) if pending == "book" else None
        if verdict:
            # This alone decides the yes, so "ok" books, "tomorrow" does not, and only a goodbye hangs up.
            answer = verdict if verdict == "no" or (verdict == "yes" and answer != "no") else None
            meaning["stop"] = verdict == "bye"
            if verdict == "unsure" and not any(meaning.get(k) for k in ("drop", "pickup", "riders", "vehicle", "cancel")) \
                    and not any(word in norm(said) for word in CANCEL_WORDS):
                return YES_OR_NO  # the read-back still stands
        if last and meaning.get("unclear") and not verdict and not any(meaning.get(k) for k in heard):
            return again(last)  # nothing changes, so what was asked still stands
        # A question about the booked cab is answered by code, and changes nothing.
        if meaning.get("ride_question") and not d["slots"] and not d["guess"] \
                and not any(meaning.get(k) for k in ("drop", "pickup", "riders", "vehicle", "cancel")):
            status = ride_status(self.store)
            if status:
                return status
        offer, asked = d.pop("offer", None), d.pop("asked_vehicle", None)
        if asked and answer == "yes" and not meaning.get("vehicle"):
            meaning["vehicle"] = asked
        elif asked and answer == "no":
            d["declined"] = True
        if meaning.get("cheapest") and not vehicle_said(said):
            # Code knows the fares, so it picks. A change means it is read back before booking.
            riders = int(meaning.get("riders") or d["riders"] or 1)
            fits = self.vehicles(riders)
            if fits:
                meaning["vehicle"] = fits[0]
        home = lambda m: bool(m) and norm(m.get("query")) in ("home", "my home")
        if pending == "book":
            # Naming the place that was just read back ("yes, book it to Jadcherla") changes nothing.
            for slot in ("drop", "pickup"):
                mention, chosen = meaning.get(slot), d["slots"].get(slot, {}).get("id")
                if mention and chosen and (home(mention) if chosen == "home" else
                                           norm(mention.get("query")) == norm(self.store.places[chosen]["name"])):
                    meaning.pop(slot)
        new_place = any(meaning.get(k) and not home(meaning[k]) for k in ("drop", "pickup"))
        cancel = meaning.get("cancel") or any(word in norm(said) for word in CANCEL_WORDS)
        wants = any(meaning.get(k) for k in ("drop", "pickup", "riders", "vehicle"))
        if meaning.get("stop") and not (cancel or wants or answer == "yes"):
            return self.goodbye()
        if pending or cancel:
            changed = bool(meaning.get("drop") or meaning.get("pickup")
                           or (meaning.get("riders") and int(meaning["riders"]) != d["riders"])
                           or (meaning.get("vehicle") and meaning["vehicle"] != d["vehicle"]))
            d["pending"] = None
            if pending == "cancel" and answer in ("yes", "no"):
                return self.helper().cancel_ride(answer)
            d.pop("cancelling", None)
            if cancel:
                return self.cancel()
            if pending == "book" and answer == "yes" and not changed and d["quoted"] == self.trip():
                return self.book()

        # A yes to going back. The read-back still needs its own yes.
        if offer and answer == "yes" and not new_place and not said.rstrip().endswith("?"):
            vehicle = meaning.get("vehicle") or offer["vehicle"]
            if not meaning.get("vehicle") and vehicle in self.avoided:
                vehicle = None
            self.set_trip(drop_id=offer["dst"], pickup_id=offer["src"],
                          riders=meaning.get("riders") or offer["riders"], vehicle=vehicle)
            return self.next_step()

        # An older suggestion is dropped, so a "yes" to another question cannot confirm it.
        if d["guess"]:
            name = self.store.places[d["guess"]["queue"][0]]["name"]
            if norm(" ".join(name.split()[:2])) not in norm(last):
                d["guess"] = None

        # A yes or no to a place the code just asked about.
        asking = said.rstrip().endswith("?")
        if d["guess"] and not new_place and not asking and answer in ("yes", "no"):
            guess = d["guess"]
            if answer == "yes":
                self.helper().fill(guess["slot"], guess["queue"][0], guess["mention"])
                held = d.pop("held", None)
                if held and held["slot"] not in d["slots"]:
                    d["guess"] = held
                    return self.helper().ask_guess()
                # Ask the next thing from code, or the model may search for the same place again.
                return self.next_step()
            else:
                guess["queue"].pop(0)
                d["misses"] += 1
                if d["misses"] >= MAX_MISSES or not guess["queue"]:
                    return self.helper().give_up()
                return self.helper().ask_guess()
        # Plain facts are recorded by code, so nothing depends on the model remembering to.
        elif not asking:
            facts = {}
            if meaning.get("riders"):
                facts["riders"] = meaning["riders"]
            if meaning.get("vehicle") in VEHICLES:
                facts["vehicle"] = meaning["vehicle"]
            asked_home = re.search(r"pick.*home", last, re.I)
            if home(meaning.get("pickup")) or (asked_home and answer == "yes" and not new_place):
                facts["pickup_id"] = "home"
            if facts and "error" not in self.set_trip(**facts) and not new_place:
                if not self.state()["still_needed"]:
                    return self.read_back()
                suggestion = self.suggest_vehicle()
                if suggestion:
                    return suggestion
        return self.think(said)

    def trip(self):
        slots = self.d["slots"]
        return [slots.get("pickup", {}).get("id"), slots.get("drop", {}).get("id"),
                self.d["riders"], self.d["vehicle"]]

    def book(self):
        reply = self.helper().book()
        self.store.run("DELETE FROM drafts WHERE id=?", self.d["id"])
        self.d = self.fresh(self.d["history"])  # the call goes on; the next trip is a new one
        self.done = True
        return reply

    def goodbye(self):
        """They are done. Nothing is booked, and the next call starts fresh."""
        self.store.run("DELETE FROM drafts WHERE id=?", self.d["id"])
        self.d = self.fresh(self.d["history"])
        self.done = True
        return "Sure. Call us again for anything. Bye."

    def cancel(self):
        if self.d["slots"]:
            self.store.run("DELETE FROM drafts WHERE id=?", self.d["id"])
            self.d = self.fresh(self.d["history"])
            return "Cancelled. Nothing was booked."
        reply = self.helper().cancel_request()
        if self.d.get("cancelling"):
            self.d["pending"] = "cancel"
        return reply

    # --- the model's turn ---

    def facts(self):
        d, places = self.d, self.store.places
        ids = list(dict.fromkeys(self.store.known() + list(d["found"])))
        rows = [{"id": i, "name": places[i]["name"], "area": places[i]["landmark"],
                 "km_from_home": round(self.store.distance("home", i)), "past_visits": self.store.visits(i),
                 "nicknames": self.store.nicknames(i)} for i in ids]
        ride = self.helper().last_ride()
        return ("Today: {}\nName: {}\nFamily notes: {}\nUsual vehicle: {}\nHome address: {}\nPlaces: {}\n"
                "Trip so far: {}\nBooked ride: {}").format(
            dt.date.today(), self.store.name or "unknown", self.store.notes or "none",
            self.usual_vehicle() or "none yet", places["home"]["landmark"], json.dumps(rows, ensure_ascii=False),
            json.dumps(self.state(), ensure_ascii=False), ride[1] if ride else "none")

    def state(self):
        d, slots = self.d, self.d["slots"]
        name = lambda slot: label(self.store, slots[slot]["id"]) if slot in slots else None
        state = {"destination": name("drop"), "pickup": name("pickup"), "people": d["riders"],
                 "vehicle": d["vehicle"]}
        if "drop" in slots:
            start = slots.get("pickup", {}).get("id", "home")
            state["fares_rupees"] = {v: fare(self.store, v, start, slots["drop"]["id"])
                                     for v in self.vehicles(d["riders"] or 1)}
        state["still_needed"] = [k for k in ("destination", "people", "pickup", "vehicle") if not state[k]]
        return state

    def next_step(self):
        """A safe question from code, used when the model's reply cannot be trusted."""
        need = self.state()["still_needed"]
        if not need:
            return self.read_back()
        if need[0] == "vehicle":
            suggestion = self.suggest_vehicle()
            if suggestion:
                return suggestion
            fares = self.state()["fares_rupees"]
            return "Which vehicle do you want? {}.".format(
                ", ".join("{} Rs {}".format(v, f) for v, f in fares.items()))
        return {"destination": "Where do you want to go?",
                "people": "How many people will travel?",
                "pickup": "Should we pick you up from your home {}?".format(
                    self.store.places["home"]["landmark"])}[need[0]]

    def think(self, said):
        system = {"role": "system", "content": PROMPT + self.facts()}
        messages = [system] + self.d["history"] + [{"role": "user", "content": said}]
        seen = " ".join(m.get("content") or "" for m in messages)
        for _ in range(MAX_STEPS):
            message = self.sarvam.step(messages, TOOLS)
            calls = message.get("tool_calls")
            if not calls:
                return self.checked((message.get("content") or "").strip(), seen)
            messages.append(message)
            self.used.append(message)
            final = None
            for call in calls:
                result = self.run_tool(call["function"]["name"], call["function"]["arguments"], said)
                if isinstance(result, str):  # words the code wants said exactly
                    final, result = result, {"said_to_person": result}
                content = json.dumps(result, ensure_ascii=False)
                seen += " " + content
                answered = {"role": "tool", "tool_call_id": call["id"], "content": content}
                messages.append(answered)
                self.used.append(answered)
            if final:
                return final
        return self.next_step()

    def checked(self, reply, seen):
        """Reject a claim of booking, or a number that no tool or fact gave."""
        claims = re.search(r"\b(is|been|have|i've|ride) +(now +)?(booked|confirmed)\b|driver .* arriv",
                           reply, re.I)
        known = set(re.findall(r"\d+", seen.replace(",", "")))
        invented = [n for n in re.findall(r"\d+", reply.replace(",", "")) if len(n) > 1 and n not in known]
        booked = self.helper().last_ride()
        if not reply or invented or (claims and not booked):
            return self.helper().ask_guess() if self.suggested else self.next_step()
        if self.suggested:  # their "yes" will mean this place, so the reply has to name it
            name = self.store.places[self.suggested]["name"]
            if norm(" ".join(name.split()[:2])) not in norm(reply):
                return self.helper().ask_guess()
        return reply

    def run_tool(self, name, arguments, said):
        try:
            args = json.loads(arguments or "{}")
            if name == "find_place":
                return self.find_place(said, **args)
            if name == "set_trip":
                return self.set_trip(**args)
            if name == "read_back":
                return self.read_back() if not self.state()["still_needed"] else self.state()
            if name == "cancel_ride":
                return self.cancel()
            if name == "tell_family":
                if not self.state()["still_needed"]:  # nothing is uncertain: they can book it themselves
                    return {"error": "The whole trip is known. Call read_back so they can say yes to booking."}
                self.store.message(str(args["message"]))
                return {"sent": True}
            return {"error": "no such tool"}
        except (TypeError, ValueError, KeyError):
            return {"error": "bad arguments"}

    def find_place(self, said, query, words="", slot="drop", name=None, generic=False,
                   days_ago_min=None, days_ago_max=None):
        days = [days_ago_min or 0, days_ago_max] if days_ago_max else None
        mention = {"words": words or query, "name": name, "generic": generic, "days_ago": days, "places": []}
        slot = slot if slot in ("drop", "pickup") else "drop"
        if norm(query) in ("home", "my home"):
            return self.set_trip(**{slot + "_id": "home"})
        said_so = bool(norm(words)) and norm(words) in norm(said)
        mention["words"] = words if said_so else None  # only their own words become a nickname
        kind, result = resolve(self.store, dict(mention, words=words or query, query=query))
        if kind in ("sure", "likely"):
            self.helper().fill(slot, result, mention)
            return {"certainty": "sure", "recorded": self.state()}
        ids = result or [] if kind == "ask" else []
        if not ids and not name and self.search is search_map:
            # For a kind of place ("orthopaedic hospital") Google ranks far better than the free map.
            ids = self.keep(search_google(query, self.store.point("home")))
        if not ids:
            ids = self.helper().look_up(dict(mention, query=query, words=words or query))
        if not ids and slot == "pickup":  # a building may be missing from the map, its area rarely is
            for wider in looser(query)[1:]:
                ids = self.helper().look_up(dict(mention, query=wider, words=wider, name=None))
                if ids:
                    break
        if not ids:
            self.d["misses"] += 1
            if self.d["misses"] >= MAX_MISSES:
                self.store.message("Needs help choosing a place for a ride.")
                return {"certainty": "not_found", "note": "Their family has been asked to help. Tell them."}
            if slot == "pickup":  # said by code, so it stays about the pickup
                return NO_PICKUP
            return {"certainty": "not_found"}
        # Not certain: the code asks about one place at a time, best first.
        if self.d["guess"] and self.d["guess"]["slot"] != slot:
            self.d["held"] = self.d["guess"]  # ask about that one again afterwards
        self.d["guess"], self.d["misses"] = {"slot": slot, "queue": ids[:3], "mention": mention}, 0
        self.d["slots"].pop(slot, None)
        self.suggested = ids[0]
        place = self.store.places[ids[0]]
        return {"certainty": "ask", "suggest": {"name": place["name"], "area": place["landmark"],
                                                "km_from_home": round(self.store.distance("home", ids[0]))},
                "next": "Respond to what they said, then ask if they want to go to this place."}

    def keep(self, places):
        """Hold search results for this call; they are saved only if booked."""
        for p in places:
            self.store.places[p["id"]] = self.d["found"][p["id"]] = p
        return [p["id"] for p in places]

    def set_trip(self, drop_id=None, pickup_id=None, riders=None, vehicle=None):
        d = self.d
        for slot, place in (("drop", drop_id), ("pickup", pickup_id)):
            if not place:
                continue
            if place not in self.store.places:
                return {"error": "unknown place id; call find_place first"}
            d["slots"][slot] = {"id": place, "words": None, "learn": False}
            d["guess"] = None
        if riders is not None:
            if not 1 <= int(riders) <= 6:
                return {"error": "one vehicle takes 1 to 6 people"}
            d["riders"] = int(riders)
        if vehicle:
            if vehicle not in VEHICLES:
                return {"error": "no such vehicle"}
            d["vehicle"] = vehicle
        if d["vehicle"] and d["riders"] and VEHICLES[d["vehicle"]][0] < d["riders"]:
            d["vehicle"] = None
        pickup, drop = self.trip()[:2]
        if pickup and pickup == drop:
            del d["slots"]["drop"]
            return {"error": "pickup and destination are the same"}
        return self.state()

    def read_back(self):
        d = self.d
        pickup, drop, riders, vehicle = self.trip()
        d["pending"], d["quoted"] = "book", self.trip()
        note = "Your family's note advises against {}. ".format(vehicle) if vehicle in self.avoided else ""
        return note + ("Your pickup is {}. Your destination is {}. Passengers: {}. Vehicle: {}. "
                "Fare: Rs {}. Should I book it?").format(
            label(self.store, pickup), label(self.store, drop), riders, vehicle,
            fare(self.store, vehicle, pickup, drop))
