"""Family accounts: the parents each family looks after, their phone numbers and notifications.

Demo sign-in only. Notifications are recorded and shown in the app; nothing is sent.
"""
import datetime as dt
import hashlib
import hmac
import os
import re
import sqlite3
from pathlib import Path

from cab import HERE, LANGUAGES, Store, as_place, osm, where

ID_PATTERN = r"[a-z0-9_-]{3,30}"


def phone(number):
    """Digits only, without +91 or a leading 0, so the same phone always matches."""
    digits = re.sub(r"\D", "", str(number or ""))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if not 10 <= len(digits) <= 15:
        raise ValueError("Phone numbers need 10 to 15 digits: {}".format(number))
    return digits


def phones(numbers):
    return list(dict.fromkeys(phone(n) for n in numbers or [] if str(n).strip()))


class Accounts:
    def __init__(self, folder=HERE):
        self.folder = Path(folder)
        self.db = sqlite3.connect(str(self.folder / "accounts.db"), check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, salt BLOB, hash BLOB);
            CREATE TABLE IF NOT EXISTS parents(pid INTEGER PRIMARY KEY AUTOINCREMENT, family TEXT,
                                               name TEXT, relation TEXT, notes TEXT);
            CREATE TABLE IF NOT EXISTS phones(number TEXT PRIMARY KEY, pid INTEGER);
            CREATE TABLE IF NOT EXISTS contacts(family TEXT, number TEXT, UNIQUE(family, number));
            CREATE TABLE IF NOT EXISTS events(family TEXT, pid INTEGER, body TEXT, sent_to TEXT, created TEXT);
        """)
        self.db.commit()

    def run(self, sql, *args):
        rows = self.db.execute(sql, args).fetchall()
        self.db.commit()
        return rows

    # --- sign-in ---

    def digest(self, password, salt):
        return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 100_000)

    def register(self, user, password):
        """Create a family account. Raises ValueError with a message fit to show."""
        user = user.strip().lower()
        if not re.fullmatch(ID_PATTERN, user):
            raise ValueError("ID: 3 to 30 letters, numbers, - or _.")
        if len(password) < 4:
            raise ValueError("Password: at least 4 characters.")
        if self.run("SELECT 1 FROM users WHERE id=?", user):
            raise ValueError("That ID is taken.")
        salt = os.urandom(16)
        self.run("INSERT INTO users VALUES(?,?,?)", user, salt, self.digest(password, salt))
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
        return Store(self.folder / "parent-{}.db".format(int(pid)))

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
        home = None
        if not pid or address != self.home_address(pid):
            rows = (geocode or osm)(address, limit=1) if address else []
            if not rows:
                raise ValueError("Could not find that home address. Try the area and city.")
            home = as_place(rows[0])
            # Read back the words the family gave, not the map's long ward names.
            home.update(id="home", name="Home", category="home", address=address, landmark=where(address))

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
            found.append({"pid": pid, "name": name, "relation": relation, "notes": notes,
                          "language": store.language(), "address": store.places["home"]["address"],
                          "phones": [n for (n,) in self.run("SELECT number FROM phones WHERE pid=?", pid)]})
            store.db.close()
        return found

    def caller(self, family, number):
        """The pid of this family's parent who has that number, or None."""
        rows = self.run("SELECT p.pid FROM phones f JOIN parents p ON p.pid=f.pid "
                        "WHERE f.number=? AND p.family=?", phone(number), family)
        return rows[0][0] if rows else None

    def parent_name(self, pid):
        return self.run("SELECT name FROM parents WHERE pid=?", pid)[0][0]

    # --- notifications ---

    def contacts(self, family):
        return [n for (n,) in self.run("SELECT number FROM contacts WHERE family=?", family)]

    def save_contacts(self, family, numbers):
        numbers = phones(numbers)
        self.run("DELETE FROM contacts WHERE family=?", family)
        for number in numbers:
            self.run("INSERT INTO contacts VALUES(?,?)", family, number)

    def notify(self, family, pid, body):
        """Record a notification for the family. A real app would send it to these numbers."""
        text = "{}: {}".format(self.parent_name(pid), body)
        self.run("INSERT INTO events VALUES(?,?,?,?,?)", family, pid, text,
                 ", ".join(self.contacts(family)), dt.datetime.now().strftime("%d %b, %H:%M"))

    def events(self, family):
        return [{"body": b, "sent_to": s, "when": w} for b, s, w in self.run(
            "SELECT body, sent_to, created FROM events WHERE family=? ORDER BY rowid DESC LIMIT 30", family)]

    def overview(self, family):
        return {"id": family, "parents": self.parents(family), "contacts": self.contacts(family),
                "events": self.events(family)}
