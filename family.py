"""Family accounts: the parents each family looks after, their phone numbers and notifications.

Demo sign-in only. Notifications are recorded and shown in the app; nothing is sent.
"""
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import sqlite3
import threading
from pathlib import Path

from cab import HERE, LANGUAGES, Store, as_place, google_home, looser, osm, rides, where

ID_PATTERN = r"[a-z0-9_-]{3,30}"
TOO_WIDE = ("city", "state", "state_district", "county", "country")  # map results that are not an address
VAGUE = "Add the area and city to the home address, for example Indiranagar, Bengaluru. A city alone is too vague."


def phone(number):
    """Digits only, without +91 or a leading 0, so the same phone always matches."""
    digits = re.sub(r"\D", "", str(number or ""))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if str(number).strip().startswith("+91") and len(digits) != 10:
        raise ValueError("Indian phone numbers need 10 digits: {}".format(number))
    if not 10 <= len(digits) <= 15:
        raise ValueError("Phone numbers need 10 to 15 digits: {}".format(number))
    return digits


def check_address(address):
    if len(re.findall(r"[^\s,]+", address)) < 2:
        raise ValueError(VAGUE)


def find_home(address, geocode=None, backup=None):
    """The map's best match for a home address. Raises ValueError with words fit to show."""
    check_address(address)
    for query in looser(address):
        rows = (geocode or osm)(query, limit=1)
        if rows:
            if rows[0].get("addresstype") in TOO_WIDE:
                raise ValueError(VAGUE)
            return rows[0]
    if backup or not geocode:  # tests bring their own map, and must not reach Google
        row = (backup or google_home)(address)
        if row:
            return row
    raise ValueError("Could not find that home address. Try the area and city, or place the pin yourself.")


def address_at(lat, lon, lookup=None):
    """A short address for a spot, the way a person might say it: place, area, city."""
    row = (lookup or osm)(None, lat=lat, lon=lon, zoom=18)
    at = row.get("address", {})
    choices = ([row.get("name"), at.get("road")], [at.get("neighbourhood"), at.get("suburb"), at.get("city_district")],
               [at.get("city"), at.get("town"), at.get("village"), at.get("county"), at.get("state")])
    parts = []
    for names in choices:  # "Ward 105 ..." means nothing to someone on the phone
        part = next((n for n in names if n and not n.startswith("Ward ") and n not in parts), None)
        if part:
            parts.append(part)
    if len(parts) < 2:
        raise ValueError("The map has no address there. Type it yourself.")
    return ", ".join(parts)


def phones(numbers):
    return list(dict.fromkeys(phone(n) for n in numbers or [] if str(n).strip()))


class Accounts:
    def __init__(self, folder=HERE):
        self.folder = Path(folder)
        self.writing = threading.RLock()  # the web page and phone calls share this connection
        self.db = sqlite3.connect(str(self.folder / "accounts.db"), check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, salt BLOB, hash BLOB);
            CREATE TABLE IF NOT EXISTS parents(pid INTEGER PRIMARY KEY AUTOINCREMENT, family TEXT,
                                               name TEXT, relation TEXT, notes TEXT);
            CREATE TABLE IF NOT EXISTS phones(number TEXT PRIMARY KEY, pid INTEGER);
            CREATE TABLE IF NOT EXISTS contacts(family TEXT, number TEXT, UNIQUE(family, number));
            -- pids is a JSON list of the parents they hear about; NULL means all, including new ones.
            CREATE TABLE IF NOT EXISTS watchers(family TEXT, number TEXT, name TEXT, pids TEXT,
                                                UNIQUE(family, number));
            CREATE TABLE IF NOT EXISTS events(family TEXT, pid INTEGER, body TEXT, sent_to TEXT, created TEXT);
            CREATE TABLE IF NOT EXISTS alerts(draft TEXT, stage TEXT, UNIQUE(draft, stage));
        """)
        if "name" not in [row[1] for row in self.db.execute("PRAGMA table_info(users)")]:
            self.db.execute("ALTER TABLE users ADD COLUMN name TEXT NOT NULL DEFAULT ''")
        # Numbers saved before there were names keep hearing about everyone.
        self.db.execute("INSERT OR IGNORE INTO watchers SELECT family, number, '', NULL FROM contacts")
        self.db.execute("DELETE FROM contacts")
        self.db.commit()

    def run(self, sql, *args):
        with self.writing:
            rows = self.db.execute(sql, args).fetchall()
            self.db.commit()
        return rows

    # --- sign-in ---

    def digest(self, password, salt):
        return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 100_000)

    def register(self, user, password, name=""):
        """Create a family account. Raises ValueError with a message fit to show."""
        user = user.strip().lower()
        if not re.fullmatch(ID_PATTERN, user):
            raise ValueError("ID: 3 to 30 letters, numbers, - or _.")
        if len(password) < 8:
            raise ValueError("Password: at least 8 characters.")
        if self.run("SELECT 1 FROM users WHERE id=?", user):
            raise ValueError("That ID is taken.")
        salt = os.urandom(16)
        self.run("INSERT INTO users(id, salt, hash, name) VALUES(?,?,?,?)",
                 user, salt, self.digest(password, salt), name.strip()[:60])
        return user

    def login(self, user, password):
        """Return the family ID, or None if the ID or password is wrong."""
        user = user.strip().lower()
        rows = self.run("SELECT salt, hash FROM users WHERE id=?", user)
        if rows and hmac.compare_digest(self.digest(password, rows[0][0]), rows[0][1]):
            return user
        return None

    # --- parents ---

    def store(self, pid):
        """One parent's memory: places, trips, nicknames and bookings."""
        store = Store(self.folder / "parent-{}.db".format(int(pid)))
        for name, notes in self.run("SELECT name, notes FROM parents WHERE pid=?", int(pid)):
            store.name, store.notes = name, notes or ""
        return store

    def owns(self, family, pid):
        if not self.run("SELECT 1 FROM parents WHERE pid=? AND family=?", pid, family):
            raise ValueError("No such parent.")
        return int(pid)

    def save_parent(self, family, form, geocode=None):
        """Add a parent, or change one when the form has a pid. Returns the pid."""
        pid = form.get("pid")
        if pid:
            pid = self.owns(family, pid)
        name, address = str(form.get("name", "")).strip(), str(form.get("address", "")).strip()
        language, numbers = form.get("language"), phones(form.get("phones"))
        if not name:
            raise ValueError("Enter their name.")
        if language not in LANGUAGES:
            raise ValueError("Choose a language.")
        if not numbers:
            raise ValueError("Add at least one phone number for them.")
        for number in numbers:
            owner = self.run("SELECT pid FROM phones WHERE number=?", number)
            if owner and owner[0][0] != pid:
                raise ValueError("{} is already registered.".format(number))
        home, pin = None, form.get("pin")
        if pin:  # the family pointed at the spot on the map, which beats any search
            lat, lon = float(pin[0]), float(pin[1])
            if not (6 <= lat <= 38 and 68 <= lon <= 98):
                raise ValueError("Put the home pin inside India.")
            check_address(address)
            home = {"lat": lat, "lon": lon, "found": "Pin placed by the family"}
        elif not pid or address != self.home_address(pid):
            row = find_home(address, geocode)
            home = as_place(row)
            home["found"] = row["display_name"]  # the family checks the map got it right
        if home:  # read back the words the family gave, not the map's long ward names
            home.update(id="home", name="Home", category="home", address=address, landmark=where(address),
                        nicknames=[])

        values = (name, str(form.get("relation", "")).strip(), str(form.get("notes", "")).strip())
        if pid:
            self.run("UPDATE parents SET name=?, relation=?, notes=? WHERE pid=?", *values, pid)
        else:
            cursor = self.db.execute("INSERT INTO parents(family, name, relation, notes) VALUES(?,?,?,?)",
                                     (family,) + values)
            pid = cursor.lastrowid
        self.run("DELETE FROM phones WHERE pid=?", pid)
        for number in numbers:
            self.run("INSERT INTO phones VALUES(?,?)", number, pid)
        store = self.store(pid)
        store.register(language)
        if home:
            store.add_place(home)
        store.db.close()
        return pid

    def home_address(self, pid):
        store = self.store(pid)
        address = store.places.get("home", {}).get("address", "")
        store.db.close()
        return address

    def delete_parent(self, family, pid):
        pid = self.owns(family, pid)
        for table in ("parents", "phones", "events"):
            self.run("DELETE FROM {} WHERE pid=?".format(table), pid)
        (self.folder / "parent-{}.db".format(pid)).unlink()

    def parents(self, family):
        found = []
        for pid, name, relation, notes in self.run(
                "SELECT pid, name, relation, notes FROM parents WHERE family=? ORDER BY name", family):
            store = self.store(pid)
            home = store.places["home"]
            found.append({"found": home.get("found", ""), "at": [home["lat"], home["lon"]], "pid": pid, "name": name, "relation": relation, "notes": notes,
                          "language": store.language(), "address": store.places["home"]["address"],
                          "phones": [n for (n,) in self.run("SELECT number FROM phones WHERE pid=?", pid)]})
            store.db.close()
        return found

    def caller(self, family, number):
        """The pid of this family's parent who has that number, or None."""
        rows = self.run("SELECT p.pid FROM phones f JOIN parents p ON p.pid=f.pid "
                        "WHERE f.number=? AND p.family=?", phone(number), family)
        return rows[0][0] if rows else None

    def find(self, number):
        """(family, pid) for a number on a real call. Each number belongs to one parent."""
        rows = self.run("SELECT p.family, p.pid FROM phones f JOIN parents p ON p.pid=f.pid WHERE f.number=?",
                        phone(number))
        return rows[0] if rows else None

    def parent_name(self, pid):
        return self.run("SELECT name FROM parents WHERE pid=?", pid)[0][0]

    # --- notifications ---

    def watchers(self, family):
        return [{"name": name, "number": number, "pids": json.loads(pids) if pids else None}
                for name, number, pids in self.run(
                    "SELECT name, number, pids FROM watchers WHERE family=? ORDER BY rowid", family)]

    def save_watcher(self, family, form):
        """Add someone to notify, or change them. Their number identifies them."""
        name, number = str(form.get("name", "")).strip(), phone(form.get("number"))
        if not name:
            raise ValueError("Enter the name of the person to notify.")
        pids = form.get("pids")
        if pids is not None:
            pids = [self.owns(family, pid) for pid in pids]
            if not pids:
                raise ValueError("Choose at least one parent for them to hear about.")
        old = form.get("old_number")
        if old and phone(old) != number:
            self.delete_watcher(family, old)
        self.run("INSERT OR REPLACE INTO watchers VALUES(?,?,?,?)",
                 family, number, name, None if pids is None else json.dumps(pids))

    def delete_watcher(self, family, number):
        self.run("DELETE FROM watchers WHERE family=? AND number=?", family, phone(number))

    def notify(self, family, pid, body):
        """Record a notification. A real app would send it to the people who follow this parent."""
        sent_to = ", ".join("{} ({})".format(w["name"] or "Family", w["number"]) for w in self.watchers(family)
                            if w["pids"] is None or pid in w["pids"])
        self.run("INSERT INTO events VALUES(?,?,?,?,?)", family, pid,
                 "{}: {}".format(self.parent_name(pid), body), sent_to,
                 dt.datetime.now().strftime("%d %b, %H:%M"))

    def events(self, family, pid=None):
        """Newest first: everything for the family, or one parent's history."""
        if pid is None:
            rows = self.run("SELECT body, sent_to, created FROM events WHERE family=? "
                            "ORDER BY rowid DESC LIMIT 30", family)
        else:
            rows = self.run("SELECT body, sent_to, created FROM events WHERE family=? AND pid=? "
                            "ORDER BY rowid DESC LIMIT 100", family, self.owns(family, pid))
        return [{"body": b, "sent_to": s, "when": w} for b, s, w in rows]

    def track(self, family):
        """Each parent's latest ride. Tells the family once when the cab arrives and when it gets there.

        Stages are only looked at when the app is open, so there is no background job.
        """
        found = {}
        for (pid,) in self.run("SELECT pid FROM parents WHERE family=?", family):
            store = self.store(pid)
            booked = rides(store)
            store.db.close()
            if not booked:
                continue
            ride = found[pid] = booked[0]
            news = (("arrived", ("arrived", "riding", "reached"), "The cab is outside."),
                    ("reached", ("reached",), "Reached {}.".format(ride["to"])))
            for name, stages, body in news:
                if ride["stage"] in stages and not self.run(
                        "SELECT 1 FROM alerts WHERE draft=? AND stage=?", ride["id"], name):
                    self.run("INSERT INTO alerts VALUES(?,?)", ride["id"], name)
                    self.notify(family, pid, body)
        return found

    def shared(self, draft):
        """What anyone holding a ride's tracking link may see. The OTP is left out.

        The ride id is random, and the link stops working when the ride is 2 hours old.
        """
        for pid, name in self.run("SELECT pid, name FROM parents"):
            store = self.store(pid)
            found = [r for r in rides(store) if r["id"] == draft]
            store.db.close()
            if found:
                return dict({k: v for k, v in found[0].items() if k not in ("id", "otp")}, name=name)
        return None

    def overview(self, family):
        rides_now = self.track(family)  # first, so its alerts are in the events below
        name = self.run("SELECT name FROM users WHERE id=?", family)
        return {"id": family, "name": name[0][0] if name else "", "rides": rides_now, "parents": self.parents(family), "watchers": self.watchers(family),
                "events": self.events(family)}
