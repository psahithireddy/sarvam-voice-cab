"""Typed demo of the voice cab booking flow. All rides, places and fares are mock.

Code controls the steps and the memory. Sarvam 105B only reads what was said,
and Sarvam Translate words the replies. Storage is not encrypted yet.
"""
import datetime as dt
import difflib
import getpass
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).parent
RADIUS_KM = 50  # most rides are within this distance of home
LANGUAGES = "en-IN te-IN hi-IN ta-IN kn-IN ml-IN mr-IN bn-IN gu-IN pa-IN od-IN".split()
# name: (seats, base fare, fare per km)
VEHICLES = {"auto": (3, 30, 15), "car": (4, 60, 20), "large car": (6, 90, 28)}
DRAFT_MINUTES = 15
# The simulated ride: seconds after booking at which each stage begins.
STAGES = ((0, "booked"), (30, "arrived"), (60, "riding"), (150, "reached"))
MAX_MISSES = 3
# Checked in code too, so a cancel request is never missed by the model.
CANCEL_WORDS = ("cancel", "క్యాన్సిల్", "కాన్సల్", "రద్దు", "कैंसल", "रद्द")
# Asking for the cheapest one picks the vehicle, so code must not miss it either.
CHEAP_WORDS = ("cheap", "चीप", "सस्त", "ਚੀਪ", "ਸਸਤ", "చీప్")


def norm(words):
    return " ".join(re.sub(r"[.,!?\"']", " ", (words or "").lower()).split())


def km_between(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 12742 * math.asin(math.sqrt(h))


def osm(query, **extra):
    """Search the map for words, or with query None, ask what is at lat and lon."""
    params = dict({"format": "jsonv2", "accept-language": "en"}, **extra)
    if query is not None:
        params.update(q=query, countrycodes="in")
    page = "reverse" if query is None else "search"
    request = urllib.request.Request(
        "https://nominatim.openstreetmap.org/{}?{}".format(page, urllib.parse.urlencode(params)),
        headers={"User-Agent": "cab-voice-hackathon-demo"})
    with osm.lock:  # the free service allows one request a second
        wait = 1.1 - (time.monotonic() - osm.last)
        if wait > 0:
            time.sleep(wait)
        osm.last = time.monotonic()
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


osm.last, osm.lock = 0.0, threading.Lock()


def looser(address):
    """The address, then with its most exact parts (flat, building, pincode) trimmed off.

    OpenStreetMap often lacks those. At least two parts stay, so a bare city never counts.
    """
    address = " ".join(re.sub(r"\b\d{3} ?\d{3}\b", " ", address).split()).strip(" ,-")
    parts = [p.strip() for p in address.split(",") if p.strip()]
    if len(parts) < 2:
        parts, joiner = address.split(), " "
    else:
        joiner = ", "
    tries = [joiner.join(parts[i:]) for i in range(max(len(parts) - 1, 1))]
    return tries[:1] + tries[1:][-4:]  # the free service is slow, so only a few tries


def as_place(row):
    parts = [x.strip() for x in row["display_name"].split(",")]
    return {"id": "map-{}".format(row["place_id"]), "name": parts[0], "category": row.get("type", ""),
            "named": bool(row.get("name")),
            "landmark": "in " + ", ".join(parts[1:3]), "lat": float(row["lat"]), "lon": float(row["lon"]),
            "nicknames": []}


def rank(place, query, home):
    """An exact name first, then named places, then unnamed ones. Nearest first in each group."""
    plain = lambda words: " ".join(w.rstrip("s") for w in norm(words).split())
    kind = plain(place["category"].replace("_", " "))
    if not place["named"] or plain(place["name"]) == kind:  # a bare "hospital" says nothing
        group = 2
    elif plain(place["name"]) == plain(query) and plain(query) != kind:
        group = 0
    else:
        group = 1
    return group, km_between(home, (place["lat"], place["lon"]))


def env_key(name):
    """Read a key from the environment or .env. Never print it."""
    env_file = HERE / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            key, _, value = line.partition("=")
            if key.strip() == name and value.strip():
                os.environ.setdefault(name, value.strip().strip("\"'"))
    return os.environ.get(name)


def where(area):
    """Put "in" before an address part, unless it already starts with "behind", "near" and so on."""
    return area if area.lower().startswith(("behind", "near", "opp", "beside", "next", "above")) else "in " + area


def google_home(address):
    """Google's best match for a home address, for spellings OpenStreetMap does not know. None if no luck."""
    key = env_key("GOOGLE_PLACES_API_KEY")
    if not key:
        return None
    request = urllib.request.Request(
        "https://places.googleapis.com/v1/places:searchText",
        data=json.dumps({"textQuery": address, "regionCode": "IN", "languageCode": "en", "pageSize": 1}).encode(),
        headers={"Content-Type": "application/json", "X-Goog-Api-Key": key,
                 "X-Goog-FieldMask": "places.formattedAddress,places.location,places.types"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            rows = json.load(response).get("places", [])
    except (urllib.error.URLError, OSError) as error:
        print("Google search failed:", type(error).__name__)
        return None
    if not rows:
        return None
    found = rows[0].get("formattedAddress", address)
    # Google tags villages and cities alike. A broad match counts only if it is the area they typed
    # first, so "Some Colony, Mahabubnagar" never lands on the whole city.
    broad = {"locality", "administrative_area_level_1", "administrative_area_level_3", "country"}
    if broad & set(rows[0].get("types", [])):
        typed, got = (words.split(",")[0].strip().lower() for words in (address, found))
        if difflib.SequenceMatcher(None, typed, got).ratio() < 0.75:
            return None
    return {"place_id": "google-home", "lat": rows[0]["location"]["latitude"],
            "lon": rows[0]["location"]["longitude"], "display_name": found}


def search_google(query, home):
    """Backup for places OpenStreetMap lacks. Sends the words and a rough area to Google."""
    key = env_key("GOOGLE_PLACES_API_KEY")
    if not key:
        return []
    centre = {"latitude": round(home[0], 2), "longitude": round(home[1], 2)}
    request = urllib.request.Request(
        "https://places.googleapis.com/v1/places:searchText",
        data=json.dumps({"textQuery": query, "regionCode": "IN", "languageCode": "en", "pageSize": 5,
                         "locationBias": {"circle": {"center": centre, "radius": RADIUS_KM * 1000.0}}}).encode(),
        headers={"Content-Type": "application/json", "X-Goog-Api-Key": key,
                 "X-Goog-FieldMask": "places.id,places.displayName,places.formattedAddress,"
                                     "places.location,places.primaryType"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            rows = json.load(response).get("places", [])
    except urllib.error.HTTPError as error:
        print("Google search failed: HTTP", error.code)
        return []
    found = []
    for row in rows:
        address = [x.strip() for x in row.get("formattedAddress", "").split(",")]
        found.append({"id": "map-g-" + row["id"], "name": row["displayName"]["text"],
                      "category": row.get("primaryType", ""), "named": True,
                      "landmark": where(", ".join(address[-5:-3] or address[:2])),
                      "lat": row["location"]["latitude"], "lon": row["location"]["longitude"],
                      "nicknames": []})
    near = [f for f in found if km_between(home, (f["lat"], f["lon"])) <= RADIUS_KM]
    return near[:3]  # Google's order is by relevance


def search_map(query, home):
    """Live OpenStreetMap search around home, nearest first. Sends the words and a rough area."""
    lat, lon = round(home[0], 2), round(home[1], 2)
    dlat, dlon = RADIUS_KM / 111, RADIUS_KM / (111 * math.cos(math.radians(lat)))
    box = "{},{},{},{}".format(lon - dlon, lat + dlat, lon + dlon, lat - dlat)
    found = [as_place(r) for r in osm(query, viewbox=box, bounded=1, limit=20)]
    near = [f for f in found if km_between(home, (f["lat"], f["lon"])) <= RADIUS_KM]
    if not near:
        backup = search_google(query, home)
        if backup:
            return backup
    if not near:  # a longer trip: look across India
        near = [as_place(r) for r in osm(query, limit=5)]
    near.sort(key=lambda f: rank(f, query, home))
    unique = {}
    for f in near:
        unique.setdefault((f["name"], f["landmark"]), f)
    return list(unique.values())[:3]


class Store:
    """One parent's memory. Each parent has their own file, so nothing is shared."""

    def __init__(self, path):
        self.places = {}  # this profile's bookings and live map searches
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.on_message = None  # set to tell the family at once
        self.name = self.notes = ""  # what the family wrote about this parent
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS profile(language TEXT);
            CREATE TABLE IF NOT EXISTS places(id TEXT PRIMARY KEY, body TEXT);
            CREATE TABLE IF NOT EXISTS trips(place TEXT, day TEXT);
            CREATE TABLE IF NOT EXISTS nicknames(words TEXT, place TEXT, source TEXT, UNIQUE(words, place));
            CREATE TABLE IF NOT EXISTS drafts(id TEXT PRIMARY KEY, body TEXT, updated TEXT);
            CREATE TABLE IF NOT EXISTS bookings(draft_id TEXT UNIQUE, details TEXT, created TEXT);
            CREATE TABLE IF NOT EXISTS messages(body TEXT, created TEXT);
            CREATE TABLE IF NOT EXISTS rides(draft_id TEXT UNIQUE, src TEXT, dst TEXT, riders INTEGER,
                                             vehicle TEXT, created TEXT);
        """)
        self.db.commit()
        for (body,) in self.run("SELECT body FROM places"):
            place = json.loads(body)
            self.places[place["id"]] = place

    def add_place(self, place):
        self.places[place["id"]] = place
        self.run("INSERT OR REPLACE INTO places VALUES(?,?)", place["id"], json.dumps(place))

    def point(self, place):
        return self.places[place]["lat"], self.places[place]["lon"]

    def distance(self, a, b):
        return km_between(self.point(a), self.point(b))

    def run(self, sql, *args):
        rows = self.db.execute(sql, args).fetchall()
        self.db.commit()
        return rows

    def register(self, language):
        if language not in LANGUAGES:
            raise SystemExit("Choose one of: " + " ".join(LANGUAGES))
        self.run("DELETE FROM profile")
        self.run("INSERT INTO profile VALUES(?)", language)

    def language(self):
        rows = self.run("SELECT language FROM profile")
        return rows[0][0] if rows else None

    def known(self):
        """The parent's saved places. Unconfirmed search results are not included."""
        return [p for (p,) in self.run("SELECT id FROM places")]

    def visits(self, place, days=None):
        today = dt.date.today()
        ages = [(today - dt.date.fromisoformat(d)).days
                for (d,) in self.run("SELECT day FROM trips WHERE place=?", place)]
        return len([a for a in ages if not days or days[0] <= a <= days[1]])

    def nickname_places(self, words):
        return [p for (p,) in self.run("SELECT place FROM nicknames WHERE words=?", norm(words))]

    def nicknames(self, place):
        return [w for (w,) in self.run("SELECT words FROM nicknames WHERE place=?", place)]

    def message(self, body):
        self.run("INSERT INTO messages VALUES(?,?)", body, str(dt.datetime.now()))
        if self.on_message:
            self.on_message(body)


def stage(created):
    age = (dt.datetime.now() - dt.datetime.fromisoformat(created)).total_seconds()
    return [name for start, name in STAGES if age >= start or not start][-1]


def eta_minutes(draft):
    """The wait the parent is told. The tracking page counts it down, sped up."""
    return 4 + int(draft[:6], 16) % 6


def progress(created):
    """(stage, how far through it from 0 to 1), for moving the car on the tracking page."""
    age = (dt.datetime.now() - dt.datetime.fromisoformat(created)).total_seconds()
    name = stage(created)
    at = [n for _, n in STAGES].index(name)
    if at + 1 == len(STAGES):
        return name, 1.0
    start, end = STAGES[at][0], STAGES[at + 1][0]
    return name, min(max((age - start) / (end - start), 0.0), 1.0)


def ride_codes(draft):
    """(car number, driver's OTP) for a mock ride. A new OTP for every ride."""
    return "TS09 {:04d}".format(int(draft[:6], 16) % 10000), str(1000 + int(draft[-6:], 16) % 9000)


def rides(store):
    """Booked rides of the last 2 hours, newest first, with how far each has got."""
    recent = str(dt.datetime.now() - dt.timedelta(hours=2))
    rows = store.run("SELECT draft_id, src, dst, riders, vehicle, bookings.created FROM rides "
                     "JOIN bookings USING(draft_id) WHERE bookings.created>? ORDER BY bookings.rowid DESC", recent)
    name = lambda p: store.places.get(p, {}).get("name", p)
    found = []
    for draft, src, dst, riders, vehicle, created in rows:
        car, otp = ride_codes(draft)
        at, part = progress(created)
        point = lambda p: [store.places[p]["lat"], store.places[p]["lon"]] if p in store.places else None
        left = math.ceil(eta_minutes(draft) * (1 - part)) if at == "booked" else 0
        found.append({"id": draft, "from": name(src), "to": name(dst), "riders": riders, "vehicle": vehicle,
                      "driver": "Suresh", "car": car, "otp": otp, "fare": fare(store, vehicle, src, dst),
                      "stage": at, "progress": round(part, 3), "eta": left,
                      "pickup": point(src), "drop": point(dst)})
    return found


def ride_status(store):
    """What to tell a parent who asks about their ride, or None if there is none."""
    found = rides(store)
    if not found:
        return None
    ride = found[0]
    where = "home" if ride["to"] == "Home" else ride["to"]
    if ride["stage"] == "reached":
        return "You have reached {}. The fare was Rs {}, paid to the driver in cash.".format(where, ride["fare"])
    if ride["stage"] == "riding":
        return "You are on the way to {}. Pay the driver Rs {} in cash when you get there.".format(
            where, ride["fare"])
    now = "Your cab is outside." if ride["stage"] == "arrived" else "Your driver {} is on the way.".format(
        ride["driver"])
    otp = " ".join(ride["otp"])
    return "{} Vehicle: {}, number {}. Your OTP is {}. I repeat, {}. Pay the driver Rs {} in cash.".format(
        now, ride["vehicle"], ride["car"], otp, otp, ride["fare"])


def say_to(sarvam, english, language, name):
    """Translate a reply without translating their name ("Sahithi" once came out as "writer")."""
    hidden = english.replace("Namaste " + name, "Namaste NAME1") if name else english
    text = sarvam.say(hidden, language)
    if hidden == english:
        return text
    return text.replace("NAME1", name) if "NAME1" in text else english


def has_name(store, place, name):
    known = [store.places[place]["name"]] + store.nicknames(place)
    return any(" {} ".format(norm(name)) in " {} ".format(norm(k)) for k in known)


def resolve(store, mention):
    """Return ('sure' | 'likely', place_id) or ('ask', [candidate ids])."""
    cands = [p for p in mention.get("places") or [] if p in store.places]
    named = store.nickname_places(mention.get("words"))
    if named:
        cands = named
    elif mention.get("name"):
        # A place called by name must really have that name. Never swap in a similar one.
        cands = [p for p in store.known() if has_name(store, p, mention["name"])]
        if not cands:
            return "unknown", None
    elif mention.get("generic"):
        # "hospital" means every saved hospital, even if the model listed only one.
        word = " {} ".format(norm(mention.get("words")))
        cands += [i for i in store.known()
                  if i not in cands and word in " {} ".format(store.places[i]["category"])]
    if not cands and not mention.get("generic"):
        # A saved place asked for by its full name. One word ("hospital") is not enough to pick.
        full = [s for s in (mention.get("words"), mention.get("query")) if s and len(norm(s).split()) > 1]
        cands = [p for p in store.known() if p != "home" and any(has_name(store, p, s) for s in full)]
    days = mention.get("days_ago")
    if days:
        cands = [p for p in cands if store.visits(p, days)] or cands
    if len(cands) == 1:
        return "sure", cands[0]
    ranked = sorted(cands, key=lambda p: (-store.visits(p), store.distance("home", p)))
    if len(ranked) > 1:
        first, second = store.visits(ranked[0]), store.visits(ranked[1])
        if first >= 2 and first >= 2 * second:
            return "likely", ranked[0]
    return "ask", ranked


def fare(store, vehicle, a, b):
    _, base, per_km = VEHICLES[vehicle]
    return int(round(base + per_km * max(1, store.distance(a, b))))


def label(store, place):
    if place == "home":
        return "your home"
    return "{}, {}".format(store.places[place]["name"], store.places[place]["landmark"])


class Call:
    def __init__(self, store, search=None):
        self.store, self.search = store, search
        self.d = {"id": uuid.uuid4().hex, "slots": {}, "riders": None, "vehicle": None,
                  "guess": None, "misses": 0, "stage": "talk", "found": {}}
        self.done = False

    def start(self):
        ride = self.last_ride()
        limit = str(dt.datetime.now() - dt.timedelta(minutes=DRAFT_MINUTES))
        saved = self.store.run("SELECT body FROM drafts WHERE updated>? ORDER BY updated DESC", limit)
        if saved:
            self.d = json.loads(saved[0][0])
            self.store.places.update(self.d.get("found", {}))
            self.d["resume_to"], self.d["stage"] = self.d["stage"], "resume"
            drop = self.d["slots"].get("drop")
            where = " to " + self.store.places[drop["id"]]["name"] if drop else ""
            return "Your last call was cut. Shall we continue your trip{}?".format(where)
        if ride:
            return "You already have a ride. {} Do you need another one?".format(ride[1])
        return "Where do you want to go?"

    def save(self):
        if self.done:
            self.store.run("DELETE FROM drafts WHERE id=?", self.d["id"])
        else:
            self.store.run("INSERT OR REPLACE INTO drafts VALUES(?,?,?)",
                           self.d["id"], json.dumps(self.d), str(dt.datetime.now()))

    def hear(self, u):
        """u is the structured meaning of one thing the parent said."""
        reply = self._hear(u)
        self.save()
        return reply

    def last_ride(self):
        recent = str(dt.datetime.now() - dt.timedelta(hours=2))
        rows = self.store.run(
            "SELECT draft_id, details, created FROM bookings WHERE created>? ORDER BY created DESC", recent)
        rows = [row for row in rows if stage(row[2]) != "reached"]
        return rows[0][:2] if rows else None

    def cancel_request(self):
        d = self.d
        if not self.done and (d["slots"] or d["guess"]):
            # Nothing has been booked in this call, so just drop it.
            self.done = True
            return "Cancelled. Nothing was booked."
        ride = self.last_ride()
        if not ride:
            return "There is no booked ride to cancel."
        booked = self.store.run("SELECT created FROM bookings WHERE draft_id=?", ride[0])[0][0]
        if stage(booked) == "riding":
            return "You are already on the way, so it cannot be cancelled."
        d["cancelling"] = ride[0]
        return "Do you want to cancel this ride? {}".format(ride[1])

    def cancel_ride(self, answer):
        d = self.d
        if answer == "no":
            d.pop("cancelling")
            return "Your ride is not cancelled. It is still booked."
        if answer != "yes":
            return "Do you want to cancel the ride? Please say yes or no."
        ride = d.pop("cancelling")
        self.store.run("DELETE FROM bookings WHERE draft_id=?", ride)
        self.store.run("DELETE FROM rides WHERE draft_id=?", ride)
        self.store.run("DELETE FROM trips WHERE rowid=(SELECT MAX(rowid) FROM trips)")
        self.store.message("Cancelled the ride.")
        self.done = True
        return "Your ride is cancelled."

    def _hear(self, u):
        d, answer = self.d, u.get("answer")
        if d.get("cancelling"):
            return self.cancel_ride(answer)
        if u.get("cancel"):
            return self.cancel_request()
        if d.get("asking") == "pickup_where" and not d["guess"] and u.get("drop") and not u.get("pickup"):
            u = dict(u, pickup=u["drop"], drop=None)  # a bare place name answers the pickup question
        mentions = {k: u[k] for k in ("pickup", "drop") if u.get(k)}

        if d["stage"] == "resume":
            if answer == "yes":
                d["stage"] = d.pop("resume_to")
                return self.next_question()
            self.store.run("DELETE FROM drafts WHERE id=?", d["id"])
            self.__init__(self.store, self.search)
            d, answer = self.d, None
            if not mentions:
                return "All right. Where do you want to go?"

        # Repeating what is already agreed is not a change.
        changed = bool(mentions
                       or (u.get("riders") and int(u["riders"]) != d["riders"])
                       or (u.get("vehicle") and u["vehicle"] != d["vehicle"]))

        if d.get("asking") and not d["guess"] and not changed:
            if d["asking"] == "pickup_where":
                return "Where should we pick you up from?"
            if answer == "yes":
                self.fill("pickup", "home", {})
            elif answer == "no":
                d["asking"] = "pickup_where"
                return "Where should we pick you up from?"
            return self.next_question()

        if d["stage"] == "confirm":
            # Only a clean yes books. A yes that also changes something is read back again.
            if answer == "yes" and not changed:
                return self.book()
            if answer == "no" and not changed:
                slot = d["slots"].pop("drop")
                d["slots"].pop("pickup", None)  # ask again for the new trip
                if slot.get("words"):
                    self.store.run("DELETE FROM nicknames WHERE words=? AND place=? AND source='learned'",
                                   norm(slot["words"]), slot["id"])
                d["stage"] = "talk"
                return "I have not booked anything. Where do you want to go?"
            if not changed:
                return self.next_question()
            d["stage"] = "talk"
        elif answer == "no" and not changed and not d["guess"] and "drop" in d["slots"] and not d["riders"]:
            # They rejected the place we assumed: ask by landmark instead.
            wrong = d["slots"].pop("drop")["id"]
            queue = [x for x in self.everywhere() if x != wrong]
            if not queue:
                return self.not_found()
            d["guess"] = {"slot": "drop", "queue": queue, "mention": {}}
            return self.ask_guess()

        if d["guess"] and not mentions:
            guess = d["guess"]
            if answer == "yes":
                self.fill(guess["slot"], guess["queue"][0], guess["mention"])
                return self.next_question()
            if answer in ("no", "unknown"):
                guess["queue"].pop(0)
                d["misses"] += 1
                if d["misses"] >= MAX_MISSES or not guess["queue"]:
                    return self.give_up()
                return self.ask_guess()
            return self.ask_guess()

        if u.get("riders"):
            d["riders"], d["vehicle"] = int(u["riders"]), None
        if u.get("vehicle") in VEHICLES:
            d["vehicle"] = u["vehicle"]

        for slot, mention in mentions.items():
            d["guess"] = None
            if norm(mention.get("query")) in ("home", "my home"):
                self.fill(slot, "home", {})
                continue
            kind, result = resolve(self.store, mention)
            if kind == "unknown":
                d["slots"].pop(slot, None)
                found = self.look_up(mention)
                if found:
                    d["guess"], d["misses"] = {"slot": slot, "queue": found, "mention": mention}, 0
                    continue
                if slot == "pickup":
                    d["asking"] = "pickup_where"
                self.store.message("Please add this place: " + mention["words"])
                return ("I could not find {} on the map. I have asked your family to add it. "
                        "Please tell me another place.".format(mention["words"]))
            if kind == "ask" and not result:
                # Nothing saved fits these words, so try the map before guessing.
                found = self.look_up(mention)
                if found:
                    d["guess"], d["misses"] = {"slot": slot, "queue": found, "mention": mention}, 0
                    continue
            if kind == "ask":
                queue = result or self.everywhere()
                if not queue:
                    return self.not_found()
                d["guess"] = {"slot": slot, "queue": queue, "mention": mention}
            else:
                self.fill(slot, result, mention)
        if d["guess"]:
            return self.ask_guess()
        if not changed and "drop" not in d["slots"]:
            if answer == "unknown" and self.everywhere():
                d["guess"] = {"slot": "drop", "queue": self.everywhere(), "mention": {}}
                return self.ask_guess()
            return "Where do you want to go?"
        return self.next_question()

    def look_up(self, mention):
        if not self.search:
            return []
        try:
            for query in dict.fromkeys(mention.get(k) for k in ("query", "words", "name")):
                places = self.search(query, self.store.point("home")) if query else []
                if places:
                    for p in places:
                        self.store.places[p["id"]] = self.d["found"][p["id"]] = p
                    return [p["id"] for p in places]
        except (OSError, ValueError, KeyError) as error:
            print("Map search failed:", type(error).__name__)
        return []

    def not_found(self):
        return "I could not find that near your home. Please tell me the name or the area."

    def everywhere(self):
        return sorted((p for p in self.store.known() if p != "home"), key=self.store.visits, reverse=True)

    def fill(self, slot, place, mention):
        self.d["slots"][slot] = {"id": place, "words": mention.get("words"),
                                 "learn": not (mention.get("generic") or mention.get("days_ago"))}
        self.d["guess"], self.d["misses"] = None, 0

    def ask_guess(self):
        key = self.d["guess"]["queue"][0]
        place = self.store.places[key]
        away = max(1, round(self.store.distance("home", key)))
        what = "pickup" if self.d["guess"]["slot"] == "pickup" else "destination"
        return "Is your {} {}, which is {}, {} km from home?".format(
            what, place["name"], place["landmark"], away)

    def give_up(self):
        self.d["guess"], self.d["misses"] = None, 0
        self.store.message("Needs help choosing a place for a ride.")
        return "I could not find the place, so I have asked your family to help. Nothing is booked."

    def next_question(self):
        d = self.d
        d["asking"] = None
        if "drop" not in d["slots"]:
            return "Where do you want to go?"
        drop = d["slots"]["drop"]["id"]
        pickup = d["slots"].get("pickup", {}).get("id")
        if pickup == drop:
            del d["slots"]["drop"]
            return "The pickup and destination are the same. Where do you want to go?"
        if not d["riders"]:
            return "Your destination is {}. How many people will travel?".format(label(self.store, drop))
        fits = [v for v, spec in VEHICLES.items() if spec[0] >= d["riders"]]
        if not fits:
            d["riders"] = None
            return "One vehicle takes at most 6 people. How many will go in this one?"
        if not pickup:
            if drop == "home":
                d["asking"] = "pickup_where"
                return "Where should we pick you up from?"
            d["asking"] = "pickup_home"
            return "Should we pick you up from your home {}?".format(self.store.places["home"]["landmark"])
        if d["vehicle"] not in fits:
            d["vehicle"] = fits[0] if len(fits) == 1 else None
        if not d["vehicle"]:
            options = ", ".join("{} Rs {}".format(v, fare(self.store, v, pickup, drop)) for v in fits)
            return "Which vehicle do you want? {}.".format(options)
        d["stage"] = "confirm"
        return ("Your pickup is {}. Your destination is {}. Passengers: {}. Vehicle: {}. "
                "Fare: Rs {}. Should I book it?").format(
            label(self.store, pickup), label(self.store, drop), d["riders"], d["vehicle"],
            fare(self.store, d["vehicle"], pickup, drop))

    def book(self):
        d = self.d
        drop, pickup = d["slots"]["drop"], d["slots"]["pickup"]
        car, otp = ride_codes(d["id"])
        details = ("Your driver Suresh will arrive in {} minutes. Vehicle: {}, number {}. "
                   "Pickup: {}. Destination: {}. Tell the driver the OTP {}. "
                   "Pay the driver Rs {} in cash.").format(
            eta_minutes(d["id"]), d["vehicle"], car, label(self.store, pickup["id"]),
            label(self.store, drop["id"]), " ".join(otp),
            fare(self.store, d["vehicle"], pickup["id"], drop["id"]))
        if not self.store.run("SELECT 1 FROM bookings WHERE draft_id=?", d["id"]):
            self.store.run("INSERT INTO bookings VALUES(?,?,?)", d["id"], details, str(dt.datetime.now()))
            self.store.run("INSERT INTO trips VALUES(?,?)", drop["id"], str(dt.date.today()))
            self.store.run("INSERT INTO rides VALUES(?,?,?,?,?,?)", d["id"], pickup["id"], drop["id"],
                           d["riders"], d["vehicle"], str(dt.datetime.now()))
            self.store.message("Ride booked. " + details)
            for slot in d["slots"].values():
                if slot["id"] in d["found"]:  # a new place the parent confirmed
                    self.store.add_place(self.store.places[slot["id"]])
                if slot["words"] and slot["learn"]:
                    self.store.run("INSERT OR IGNORE INTO nicknames VALUES(?,?,'learned')",
                                   norm(slot["words"]), slot["id"])
        self.done = True
        return "Your ride is booked. {} I repeat, your OTP is {}.".format(details, " ".join(otp))


PROMPT = """Extract information from ONE sentence spoken by an elderly person booking a cab. The sentence may be in any Indian language, in native or Roman script, or in English.
Extract only what is in that sentence. The question they were asked is context only: never copy anything from it.
Reply with JSON only:
{"answer": "yes"|"no"|"unknown"|null, "drop": mention|null, "pickup": mention|null,
 "riders": number|null, "vehicle": "auto"|"car"|"large car"|null, "cancel": bool, "cheapest": bool, "stop": bool, "unclear": bool, "ride_question": bool}
mention = {"words": string, "query": string, "name": string|null, "generic": bool, "days_ago": [min,max]|null, "places": [ids]}
Rules:
- drop: wherever they want to go. Any sentence naming or describing a destination MUST have a drop.
- pickup: where to pick them up from ("... nundi", "... se", "from ..."). If the question asked where to pick them up, the place they name is the pickup.
- If they mean their own home ("intiki", "ghar se"), query is "home".
- If they give a different address, or say where they are now ("I am at...", "set my address to..."), that is the pickup and query is that place, never "home".
- name: the proper name of a particular place or person in it, always written in English letters ("KIMS", "Apollo", "Rao"). null for a type or description such as "hospital", "BP doctor" or "eye doctor".
- If they say "not X, Y", the drop is Y.
- query: what to type into an English map search, such as "eye hospital", "temple", "KIMS Hospital", "Charminar".
- words: copied exactly from the sentence, same script, without time words or "take me to".
- generic: true if words only name a type of place, such as "doctor" or "temple".
- days_ago: only for a past visit described by time. "monna" (Telugu) is [1,5]; "last week" is [5,14].
- places: EVERY id that could fit, by name, category, nicknames or landmark. All doctors for "doctor", including eye doctors. Do not choose between them.
- answer: "yes" only if the sentence itself agrees. "no" if it refuses or says wait. "unknown" only if they say they do not know. A goodbye alone ("bye", "ok bye") is not a yes: answer null. Otherwise null.
- cancel: true if they ask to cancel or stop the ride or booking.
- cheapest: true if they want the cheapest or a cheaper vehicle.
- stop: true if they want to end the call or want nothing more now ("bye", "that's all", "no need, thank you"). false for a plain "no" to one question, and for thanks that go with a yes or a request.
- unclear: true ONLY for noise, mumbling, filler ("mmm"), a bare "hello", or words with no meaning. A sentence that means something is never unclear, even with nothing to extract: a health problem ("my knees hurt", "నా మోకాళ్ళు నొప్పిగా ఉన్నాయి") is false, a question ("who is this?", "how much?") is false.
- ride_question: true if they ask about a cab already booked: where it is, when it comes, the driver, the car number, the OTP or code, or what to pay the driver ("kitna paisa dena hai"). false while they are asking to book.
- riders counts the speaker. "iddaram" and "do log" are 2.
Examples:
"monna poina doctor daggariki vellali" -> {"answer":null,"drop":{"words":"doctor","query":"doctor","name":null,"generic":true,"days_ago":[1,5],"places":[]},"pickup":null,"riders":null,"vehicle":null}
"Apollo Hospital ki vellali" -> {"answer":null,"drop":{"words":"Apollo Hospital","query":"Apollo Hospital","name":"Apollo","generic":false,"days_ago":null,"places":[]},"pickup":null,"riders":null,"vehicle":null}
"iddaram" -> {"answer":null,"drop":null,"pickup":null,"riders":2,"vehicle":null}
"haan" -> {"answer":"yes","drop":null,"pickup":null,"riders":null,"vehicle":null}
Places:
"""


# The model once read "కారు" (car) as auto, so plain vehicle words are checked in code.
VEHICLE_WORDS = {"auto": ("auto", "ఆటో", "ऑटो"), "car": ("car", "కారు", "కార్", "कार")}
# Matched as whole words only: in several scripts "car" also begins words such as "work".
OTHER_VEHICLES = {"auto": ("ஆட்டோ", "ಆಟೋ", "ഓട്ടോ", "অটো", "ઓટો", "ਆਟੋ", "ଅଟୋ"),
                  "car": ("கார்", "ಕಾರ್", "കാർ", "কার", "গাড়ি", "કાર", "ਕਾਰ", "କାର୍", "गाडी")}
LARGE_WORDS = ("large", "big", "పెద్ద", "बड़ी")
# Asked which vehicle, "a cab" means a car. Anywhere else it only means "a ride".
CAB_WORDS = ("cab", "taxi", "क्याब", "कैब", "टैक्सी", "कॅब", "टॅक्सी", "క్యాబ్", "టాక్సీ", "கேப்", "டாக்ஸி", "ಕ್ಯಾಬ್", "ಟ್ಯಾಕ್ಸಿ",
             "ക്യാബ്", "ടാക്സി", "ক্যাব", "ট্যাক্সি", "કેબ", "ટેક્સી", "ਕੈਬ", "ਟੈਕਸੀ", "କ୍ୟାବ୍", "ଟ୍ୟାକ୍ସି")
VEHICLE_QUESTION = re.compile(r"(which|what)[^.?]*vehicle|shall we take that again", re.I)


def cab_means_car(question, said):
    """"car" (or "large car") when they answer the vehicle question with "a cab", else None."""
    words = [w.strip(".,!?\u0964") for w in norm(said).split()]
    if vehicle_said(said) or not VEHICLE_QUESTION.search(question or ""):
        return None
    if not any(w == n or (not n.isascii() and w.startswith(n)) for w in words for n in CAB_WORDS):
        return None
    return "large car" if any(w in LARGE_WORDS for w in words) else "car"


def vehicle_said(said):
    """The one vehicle named in the sentence, or None if none or both are named."""
    words = [w.strip(".,!?\u0964") for w in norm(said).split()]
    found = [kind for kind, names in VEHICLE_WORDS.items()
             if any(w == n or (not n.isascii() and w.startswith(n)) for w in words for n in names)
             or any(norm(n) in words for n in OTHER_VEHICLES[kind])]
    if len(found) != 1:
        return None
    return "large car" if found == ["car"] and any(w in LARGE_WORDS for w in words) else found[0]


def grounded(meaning, said):
    """Ignore any place the model reports that the parent did not actually say."""
    if any(word in norm(said) for word in CANCEL_WORDS):
        meaning["cancel"] = True
    if any(word in norm(said) for word in CHEAP_WORDS):
        meaning["cheapest"] = True
    meaning["vehicle"] = vehicle_said(said) or meaning.get("vehicle")
    for slot in ("pickup", "drop"):
        mention = meaning.get(slot)
        if mention and (not norm(mention.get("words")) or norm(mention["words"]) not in norm(said)):
            meaning[slot] = None
    return meaning


CONFIRM = """A phone cab service has just read a trip back to an elderly caller in India and asked "Should I book it?".
Their reply may be in any Indian language or English, often mixed, as speech-to-text wrote it, in any script.
Answer with exactly one word:
yes - they agree to book it now. ANY kind of go-ahead counts: "ok", "fine", "alright", "correct", "do it", "send it",
  in whatever language, even if they also repeat the details.
no - they refuse, or say wait, stop or not now. Agreeing to book at a later time is not yes.
bye - they only want to end the call, without agreeing.
other - they ask a question, change something about the trip, or talk about something else.
unsure - noise, or you really cannot tell."""


class Sarvam:
    def __init__(self):
        env_key("SARVAM_API_KEY")
        if not os.environ.get("SARVAM_API_KEY"):
            raise SystemExit("SARVAM_API_KEY is not set. Add it to .env.")
        from sarvamai import SarvamAI
        self.client = SarvamAI(api_subscription_key=os.environ["SARVAM_API_KEY"])

    def chat(self, system, user):
        response = self.client.chat.completions(
            model="sarvam-105b-conversations", temperature=0, max_tokens=500,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        return (response.choices[0].message.content or "").strip()

    def step(self, messages, tools):
        """One model turn of the harness: either words or tool calls."""
        response = self.client.chat.completions(
            model="sarvam-105b-conversations", temperature=0, max_tokens=700, messages=messages, tools=tools)
        return response.choices[0].message.dict(exclude_none=True)

    def confirm(self, said):
        """How they answered "Should I book it?": yes, no, bye, other or unsure. Any language."""
        words = self.chat(CONFIRM, "They said: " + said).lower()
        found = re.search(r"\b(yes|no|bye|other|unsure)\b", words)
        return found.group(1) if found else "unsure"

    def understand(self, store, question, said):
        places = "\n".join(json.dumps({"id": i, "name": p["name"], "category": p["category"],
                                       "landmark": p["landmark"], "nicknames": store.nicknames(i)},
                                      ensure_ascii=False)
                           for i, p in ((i, store.places[i]) for i in store.known()))
        text = self.chat(PROMPT + places, "Question asked: {}\nThey said: {}".format(question, said))
        found = re.search(r"\{.*\}", text, re.S)
        try:
            meaning = json.loads(found.group(0)) if found else {}
        except ValueError:
            return {}
        meaning = grounded(meaning, said)
        meaning["vehicle"] = cab_means_car(question, said) or meaning.get("vehicle")
        return meaning

    def avoid(self, notes):
        """Which vehicles the family's note about this parent rules out."""
        text = self.chat(
            "A family wrote a note about an elderly person who books cabs. Vehicle types: "
            "bike (two-wheeler, pillion seat), auto (open three-wheeler), car, large car (a tall van-like car with a high step). "
            "List only the types the note clearly makes unsuitable. Reply with a JSON list only, like "
            '["auto"] or [].', "Note: " + notes)
        found = re.search(r"\[.*?\]", text, re.S)
        named = [str(v).lower() for v in json.loads(found.group(0))] if found else []
        return [v for v in VEHICLES if v.lower() in named]

    def say(self, english, language):
        """Translate a reply. Falls back to English if a number goes missing."""
        if not language:
            return english
        # The model is told to write English, but after hearing Hindi it sometimes answers in Hindi.
        # The number's language is what gets spoken, so each such sentence is translated from whatever it is.
        parts = [p for p in re.split(r"(?<=[.?!\u0964])\s+", english) if p]
        if any(mostly_indic(p) for p in parts):
            return " ".join(self.translate(p, "auto" if mostly_indic(p) else "en-IN", language) for p in parts)
        return self.translate(english, "en-IN", language)

    def translate(self, words, source, language):
        if source == language:
            return words
        text = self.client.text.translate(
            input=words, source_language_code=source, target_language_code=language,
            model="mayura:v1", mode="modern-colloquial", numerals_format="international").translated_text
        # "1 km" is often translated with the word for one, so a missing "1" is not an error.
        kept = all(n == "1" or n in text for n in re.findall(r"\d+", words))
        return text if kept else words


def mostly_indic(text):
    """Whether a good part of the letters are in an Indian script, not just a place name."""
    letters = [c for c in text if c.isalpha() or "\u0900" <= c <= "\u0d7f"]
    return sum("\u0900" <= c <= "\u0d7f" for c in letters) > 0.3 * len(letters)


def main():
    """Typed mode: a signed-in family tries a call from one parent's number."""
    from agent import Agent  # these two build on this file
    from family import Accounts
    args = sys.argv[1:]
    if "--user" not in args[:-1] or "--phone" not in args[:-1]:
        raise SystemExit("Use: python3 cab.py --user <family id> --phone <parent's number>\n"
                         "Create the family and add parents on the web page first (python3 voice.py).")
    accounts = Accounts()
    family_id = accounts.login(args[args.index("--user") + 1], getpass.getpass("Password: "))
    if not family_id:
        raise SystemExit("Wrong ID or password.")
    pid = accounts.caller(family_id, args[args.index("--phone") + 1])
    if not pid:
        raise SystemExit("That number is not registered for this family.")
    store = accounts.store(pid)
    if "--forget" in args[:-1]:
        words = norm(args[args.index("--forget") + 1])
        store.run("DELETE FROM nicknames WHERE words=? AND source='learned'", words)
        return print("Forgotten:", words)
    store.on_message = lambda body: accounts.notify(family_id, pid, body)
    accounts.notify(family_id, pid, "Called.")

    language = store.language()
    sarvam = Sarvam()
    call = Agent(sarvam, store)
    question = call.start()
    print("Assistant:", sarvam.say(question, language))
    print("(Type as the parent. 'cut' drops the call.)")
    while not call.done:
        try:
            said = input("Parent: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if said == "cut":
            break
        if not said:
            continue
        try:
            question = call.hear(said)
            print("Assistant:", sarvam.say(question, language))
        except Exception as error:  # keep the call alive; the draft is already saved
            print("Assistant: Sorry, please say that again. ({})".format(type(error).__name__))


if __name__ == "__main__":
    main()
