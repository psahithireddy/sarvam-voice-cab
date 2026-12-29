"""Checks the booking rules without calling Sarvam."""
import datetime as dt
import json
import tempfile
import threading
import time
import urllib.error
import urllib.request
import unittest

from agent import Agent
from cab import cab_means_car, Call, Sarvam, Store, rank, say_to, vehicle_said
from family import Accounts, looser, phone, address_at, find_home
from phone_api import Phone
from phone_api import serve as serve_phone
from voice import Allowance, Session, serve


def said(answer=None, **kw):
    return dict(answer=answer, **kw)


def place(words, ids, generic=False, days_ago=None):
    return {"words": words, "places": ids, "generic": generic, "days_ago": days_ago}


class Rules(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        # Sample data for tests only. The app itself starts empty.
        for key, name, category, lat in (
                ("home", "Home", "home", 17.40), ("rao", "Dr. Rao Clinic", "doctor", 17.41),
                ("vision", "Vision Eye Clinic", "eye doctor", 17.43), ("city", "City Hospital", "hospital", 17.45),
                ("temple", "Ram Temple", "temple", 17.42), ("shiva", "Shiva Temple", "temple", 17.47)):
            self.store.add_place({"id": key, "name": name, "category": category, "landmark": "in Test Area",
                                  "lat": lat, "lon": 78.45, "nicknames": []})
        for key, ago in (("rao", 2), ("rao", 32), ("rao", 61), ("vision", 20), ("temple", 7)):
            self.store.run("INSERT INTO trips VALUES(?,?)", key, str(dt.date.today() - dt.timedelta(ago)))
        self.store.run("INSERT INTO nicknames VALUES('gudi', 'temple', 'family')")

    def count(self, table):
        return self.store.run("SELECT COUNT(*) FROM " + table)[0][0]

    def to_confirm(self, mention):
        call = Call(self.store)
        call.hear(said(drop=mention))
        call.hear(said(riders=2))
        call.hear(said("yes"))  # pickup from home
        return call, call.hear(said(vehicle="auto"))

    def test_past_visit_picks_the_recent_doctor(self):
        _, reply = self.to_confirm(place("doctor", ["rao", "vision"], True, [1, 5]))
        self.assertIn("Dr. Rao Clinic", reply)

    def test_language_is_set_at_registration(self):
        self.assertIsNone(self.store.language())
        self.store.register("te-IN")
        self.assertEqual(self.store.language(), "te-IN")

    def test_other_language_falls_back_and_noise_changes_nothing(self):
        asked = []

        class Fake:
            def listen(self, wav, language="unknown"):
                asked.append(language)
                return "mmm", "ta-IN" if language == "unknown" else language

            def understand(self, store, question, heard):
                return {}

            def say(self, english, language):
                return english

            def speak(self, text, language):
                return ""

        self.store.register("te-IN")
        session = Session(Fake(), self.store, None, harness=False)
        first = session.start()["reply"]
        again = session.turn(b"")["reply"]
        self.assertEqual(asked, ["unknown", "te-IN"])
        self.assertEqual(again, "Sorry, I did not understand. " + first)
        self.assertEqual(self.count("bookings"), 0)

    def test_a_named_place_is_never_swapped_for_a_similar_one(self):
        call = Call(self.store)
        call.hear(said(drop=dict(place("City Hospital", ["city"]), name="City")))
        reply = call.hear(said(drop=dict(place("Apollo Hospital", ["city"]), name="Apollo")))
        self.assertIn("could not find Apollo", reply)
        self.assertNotIn("drop", call.d["slots"])
        self.assertIn("City Hospital", call.hear(said(drop=dict(place("City Hospital", ["city"]), name="City"))))

    def test_a_type_of_place_asks_between_all_of_them(self):
        reply = Call(self.store).hear(said(drop=place("temple", ["temple"], True)))
        self.assertIn("Is your destination", reply)

    def test_new_place_is_searched_read_back_and_saved(self):
        def search(query, area):
            return [{"id": "map-1", "name": "Test Clinic", "category": "clinic",
                     "landmark": "in Test Road", "lat": 17.44, "lon": 78.45, "nicknames": []}]
        call = Call(self.store, search)
        mention = dict(place("Test Clinic", []), name="Test")
        self.assertIn("Test Clinic", call.hear(said(drop=mention)))
        self.assertNotIn("map-1", self.store.known())
        call.hear(said("yes"))
        call.hear(said(riders=2))
        call.hear(said("yes"))
        call.hear(said(vehicle="auto"))
        call.hear(said("yes"))
        self.assertIn("map-1", self.store.known())
        self.assertEqual(self.store.nickname_places("test clinic"), ["map-1"])

    def test_cancelling_a_booked_ride_asks_first_then_confirms(self):
        call, _ = self.to_confirm(place("BP doctor", ["rao"]))
        call.hear(said("yes"))
        self.assertIn("Do you want to cancel", call.hear(said(cancel=True)))
        self.assertEqual(self.count("bookings"), 1)
        self.assertEqual(call.hear(said("yes")), "Your ride is cancelled.")
        self.assertEqual(self.count("bookings"), 0)

    def test_cancelling_before_booking_says_so(self):
        call, _ = self.to_confirm(place("BP doctor", ["rao"]))
        self.assertEqual(call.hear(said(cancel=True)), "Cancelled. Nothing was booked.")
        self.assertEqual(self.count("bookings") + self.count("drafts"), 0)

    def test_with_nothing_saved_it_asks_for_a_name_not_a_made_up_place(self):
        self.store.run("DELETE FROM places WHERE id<>'home'")
        self.assertIn("could not find", Call(self.store).hear(said(drop=place("doctor", [], True))))

    def test_search_results_rank_exact_name_then_distance(self):
        def found(name, lat, named=True, category="hospital"):
            return {"name": name, "lat": lat, "lon": 78.45, "named": named, "category": category}
        rows = [found("hospital", 17.40, named=False), found("KIMS Annexe", 17.41),
                found("KIMS Hospitals", 17.50), found("KIMS Hospital", 17.44)]
        rows.sort(key=lambda f: rank(f, "KIMS Hospital", (17.40, 78.45)))
        self.assertEqual([f["name"] for f in rows], ["KIMS Hospital", "KIMS Hospitals", "KIMS Annexe", "hospital"])

    def test_only_a_clean_yes_books(self):
        call, _ = self.to_confirm(place("BP doctor", ["rao"]))
        call.hear(said())
        call.hear(said("yes", riders=3))
        self.assertEqual(self.count("bookings"), 0)

    def test_yes_that_repeats_the_details_still_books(self):
        call, _ = self.to_confirm(place("BP doctor", ["rao"]))
        call.hear(said("yes", riders=2, vehicle="auto"))
        self.assertEqual(self.count("bookings"), 1)

    def test_no_to_an_assumed_place_asks_by_landmark(self):
        call = Call(self.store)
        call.hear(said(drop=place("doctor", ["rao", "vision"], True)))
        self.assertIn("Is your destination", call.hear(said("no")))

    def test_yes_books_once_and_learns_the_nickname(self):
        call, _ = self.to_confirm(place("BP doctor", ["rao"]))
        call.hear(said("yes"))
        call.book()
        self.assertEqual(self.count("bookings"), 1)
        self.assertEqual(self.store.nickname_places("bp doctor"), ["rao"])

    def test_generic_words_are_not_learned(self):
        call, _ = self.to_confirm(place("doctor", ["rao", "vision"], True))
        call.hear(said("yes"))
        self.assertEqual(self.store.nickname_places("doctor"), [])

    def test_dropped_call_resumes_and_books_nothing(self):
        Call(self.store).hear(said(drop=place("gudi", ["temple"])))
        again = Call(self.store)
        self.assertIn("continue", again.start())
        self.assertIn("How many", again.hear(said("yes")))
        self.assertEqual(self.count("bookings"), 0)

    def test_three_misses_asks_the_family(self):
        call = Call(self.store)
        self.assertIn("Is your destination", call.hear(said("unknown")))
        call.hear(said("no"))
        call.hear(said("no"))
        self.assertIn("family", call.hear(said("no")))
        self.assertEqual(self.count("messages"), 1)

    def test_pickup_from_home_is_confirmed(self):
        call = Call(self.store)
        call.hear(said(drop=place("BP doctor", ["rao"])))
        self.assertIn("pick you up from your home", call.hear(said(riders=2)))
        self.assertIn("pick you up from your home", call.hear(said()))
        self.assertIn("Which vehicle", call.hear(said("yes")))

    def test_pickup_elsewhere(self):
        call = Call(self.store)
        call.hear(said(drop=place("BP doctor", ["rao"])))
        call.hear(said(riders=2))
        self.assertEqual(call.hear(said("no")), "Where should we pick you up from?")
        # The model may report a bare place name as a destination.
        call.hear(said(drop=place("gudi", ["temple"])))
        reply = call.hear(said(vehicle="auto"))
        self.assertIn("pickup is Ram Temple", reply)
        self.assertIn("destination is Dr. Rao Clinic", reply)

    def test_going_home_asks_where_to_pick_up(self):
        call = Call(self.store)
        call.hear(said(drop=dict(place("intiki", []), query="home")))
        self.assertEqual(call.hear(said(riders=1)), "Where should we pick you up from?")

    def test_plain_vehicle_words_are_read_in_code(self):
        for said_words, vehicle in (("కారు", "car"), ("పెద్ద కారు", "large car"), ("ఆటో లో", "auto"),
                                    ("auto kaadu car", None), ("card", None)):
            self.assertEqual(vehicle_said(said_words), vehicle, said_words)


def geocode(address, **extra):
    return [{"place_id": 1, "display_name": address + ", India", "name": address, "lat": "17.4", "lon": "78.4"}]


class Families(unittest.TestCase):
    AMMA = {"name": "Amma", "relation": "Mother", "language": "te-IN", "address": "Test Area, Test City",
            "phones": ["+91 90000 00001", "090000-00002"]}

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.accounts = Accounts(self.folder.name)
        self.accounts.register("reddy", "test-pass-1")
        self.accounts.register("other", "test-pass-2")

    def tearDown(self):
        self.accounts.db.close()
        self.folder.cleanup()

    def test_sign_in(self):
        self.assertEqual(self.accounts.login("REDDY", "test-pass-1"), "reddy")
        self.assertIsNone(self.accounts.login("reddy", "test-pass-2"))
        for bad in (("reddy", "test-pass-1"), ("../x", "test-pass-1"), ("abc", "1")):
            with self.assertRaises(ValueError):
                self.accounts.register(*bad)

    def test_a_parent_is_recognised_by_any_of_their_numbers(self):
        pid = self.accounts.save_parent("reddy", self.AMMA, geocode)
        self.assertEqual(self.accounts.caller("reddy", "9000000001"), pid)
        self.assertEqual(self.accounts.caller("reddy", "+919000000002"), pid)
        self.assertIsNone(self.accounts.caller("reddy", "9000000009"))
        self.assertIsNone(self.accounts.caller("other", "9000000001"))
        with self.assertRaises(ValueError):
            phone("123")

    def test_one_number_belongs_to_one_parent_and_families_are_separate(self):
        pid = self.accounts.save_parent("reddy", self.AMMA, geocode)
        with self.assertRaises(ValueError):
            self.accounts.save_parent("other", self.AMMA, geocode)
        with self.assertRaises(ValueError):
            self.accounts.save_parent("other", dict(self.AMMA, pid=pid, phones=["9000000003"]), geocode)
        with self.assertRaises(ValueError):
            self.accounts.delete_parent("other", pid)
        self.assertEqual(self.accounts.parents("other"), [])

    def test_editing_and_removing_a_parent(self):
        pid = self.accounts.save_parent("reddy", self.AMMA, geocode)
        self.accounts.save_parent("reddy", dict(self.AMMA, pid=pid, language="hi-IN", phones=["9000000003"]), geocode)
        [saved] = self.accounts.parents("reddy")
        self.assertEqual((saved["language"], saved["phones"]), ("hi-IN", ["9000000003"]))
        self.accounts.delete_parent("reddy", pid)
        self.assertIsNone(self.accounts.caller("reddy", "9000000003"))

    def test_the_family_is_notified(self):
        pid = self.accounts.save_parent("reddy", self.AMMA, geocode)
        self.accounts.save_watcher("reddy", {"name": "Me", "number": "9000000005"})
        store = self.accounts.store(pid)
        store.on_message = lambda body: self.accounts.notify("reddy", pid, body)
        store.message("Ride booked.")
        store.db.close()
        [event] = self.accounts.events("reddy")
        self.assertEqual((event["body"], event["sent_to"]), ("Amma: Ride booked.", "Me (9000000005)"))
        self.assertEqual(self.accounts.events("other"), [])

    def test_each_person_hears_only_about_the_parents_they_choose(self):
        amma = self.accounts.save_parent("reddy", self.AMMA, geocode)
        nanna = self.accounts.save_parent("reddy", dict(self.AMMA, name="Nanna", phones=["9000000004"]), geocode)
        self.accounts.save_watcher("reddy", {"name": "Me", "number": "9000000005", "pids": [amma]})
        self.accounts.save_watcher("reddy", {"name": "Husband", "number": "9000000006", "pids": None})
        self.accounts.notify("reddy", amma, "Ride booked.")
        self.accounts.notify("reddy", nanna, "Called.")
        [called, booked] = self.accounts.events("reddy")
        self.assertEqual(booked["sent_to"], "Me (9000000005), Husband (9000000006)")
        self.assertEqual(called["sent_to"], "Husband (9000000006)")
        self.assertEqual([e["body"] for e in self.accounts.events("reddy", nanna)], ["Nanna: Called."])
        with self.assertRaises(ValueError):
            self.accounts.events("other", amma)
        for bad in ({"name": "X", "number": "9000000007", "pids": [amma]},):
            with self.assertRaises(ValueError):
                self.accounts.save_watcher("other", bad)
        self.accounts.save_watcher("reddy", {"old_number": "9000000005", "name": "Me", "number": "9000000008"})
        self.assertEqual([w["number"] for w in self.accounts.watchers("reddy")], ["9000000006", "9000000008"])
        self.accounts.delete_watcher("reddy", "9000000006")
        self.assertEqual(len(self.accounts.watchers("reddy")), 1)

    def test_the_web_server_recognises_the_caller(self):
        class Fake:
            def say(self, english, language):
                return english

            def speak(self, text, language):
                return ""

        self.accounts.save_parent("reddy", self.AMMA, geocode)
        server = serve(Fake(), self.accounts, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base, cookie = "http://127.0.0.1:%d" % server.server_address[1], {}

        def post(path, body=None):
            request = urllib.request.Request(base + path, data=json.dumps(body or {}).encode(),
                                             headers=dict({"X-Cab": "1"}, **cookie))
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    if response.headers.get("Set-Cookie"):
                        cookie["Cookie"] = response.headers["Set-Cookie"].split(";")[0]
                    return response.status, json.load(response)
            except urllib.error.HTTPError as error:
                return error.code, json.load(error)

        try:
            self.assertEqual(post("/call", {"number": "9000000001"})[0], 401)
            post("/login", {"id": "reddy", "password": "test-pass-1"})
            self.assertEqual(post("/start")[0], 400)
            self.assertEqual(post("/call", {"number": "9000000009"})[0], 404)
            self.assertEqual(post("/call", {"number": "9000000001"})[1]["name"], "Amma")
            self.assertEqual(post("/start")[1]["reply"], "Namaste Amma. I am your cab booking service. "
                             "Would you like to book a cab to somewhere today?")
            self.assertIn("Called from", post("/family")[1]["events"][0]["body"])
        finally:
            server.shutdown()
            server.server_close()


class PhoneLine(unittest.TestCase):
    setUp = Families.setUp
    tearDown = Families.tearDown

    def line(self):
        class Fake(Scripted):
            def say(self, english, language):
                return "[%s] %s" % (language, english)

        def search(query, area):
            return [{"id": "map-1", "name": "Test Clinic", "category": "clinic",
                     "landmark": "in Test Road", "lat": 17.44, "lon": 78.45, "nicknames": []}]

        self.accounts.save_parent("reddy", Families.AMMA, geocode)
        self.model = Fake()
        return Phone(self.model, self.accounts, search, settle=0)

    def test_an_unknown_number_gets_nothing(self):
        reply = self.line().hear({"caller": "+919999999999", "said": "hello"})
        self.assertFalse(reply["known"])
        self.assertEqual(self.model.seen, [])

    def test_the_ride_moves_on_and_can_be_asked_about(self):
        line, call = self.line(), {"caller": "+919000000001", "call_id": "c1"}
        self.model.moves = [[("set_trip", {"pickup_id": "home"})], "Where to?"]
        line.hear(dict(call, said="hello"))
        self.model.moves = [[("find_place", {"query": "Test Clinic", "words": "clinic", "name": "Test"})], "Go there?"]
        line.hear(dict(call, said="clinic"))
        self.model.meaning = {"answer": "yes"}
        line.hear(dict(call, said="yes"))
        self.model.meaning = {"riders": 2, "vehicle": "auto"}
        line.hear(dict(call, said="two, auto"))
        self.model.meaning = {"answer": "yes"}
        booked = line.hear(dict(call, said="yes, book"))["say"]
        self.assertIn("in cash", booked)
        self.assertIn("I repeat, your OTP is", booked)

        pid = self.accounts.find("9000000001")[1]
        ago = lambda seconds: self.accounts.store(pid).run(
            "UPDATE bookings SET created=?", str(dt.datetime.now() - dt.timedelta(seconds=seconds)))
        ago(40)
        self.model.meaning = {"ride_question": True}
        again = {"caller": "+919000000001", "call_id": "c2"}
        self.assertIn("Your cab is outside.", line.hear(dict(again, said="where is my cab"))["say"])
        ago(200)
        for _ in range(2):  # the family is told once each, however often the page asks
            overview = self.accounts.overview("reddy")
        self.assertEqual(overview["rides"][pid]["stage"], "reached")
        bodies = [e["body"] for e in overview["events"]]
        self.assertEqual(sum("cab is outside" in b for b in bodies), 1)
        self.assertEqual(sum("Reached Test Clinic" in b for b in bodies), 1)
        draft = overview["rides"][pid]["id"]
        server = serve(None, self.accounts, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d/ride/" % server.server_address[1]
        try:
            with urllib.request.urlopen(base + draft + ".json", timeout=5) as response:
                shared = json.load(response)
            self.assertEqual((shared["name"], shared["to"], shared["stage"]), ("Amma", "Test Clinic", "reached"))
            self.assertNotIn("otp", shared)
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(base + "0" * 32 + ".json", timeout=5)
        finally:
            server.shutdown()
            server.server_close()

        later = {"caller": "+919000000001", "call_id": "c3"}
        self.model.meaning = {}
        self.assertNotIn("already have a ride", line.hear(dict(later, said="hello"))["say"])

    def test_the_public_app_also_answers_phone_calls(self):
        class Fake:
            def say(self, english, language):
                return english

        self.accounts.save_parent("reddy", self.AMMA if hasattr(self, "AMMA") else Families.AMMA, geocode)
        server = serve(Fake(), self.accounts, 0, token="secret", phone_allowance=Allowance(1, 1))
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def post(path, token):
            request = urllib.request.Request(
                "http://127.0.0.1:%d/phone/%s" % (server.server_address[1], path),
                data=json.dumps({"caller": "9000000001", "call_id": "c", "said": ""}).encode(),
                headers={"Authorization": "Bearer " + token})
            try:
                with urllib.request.urlopen(request, timeout=10) as response:
                    return response.status, json.load(response)
            except urllib.error.HTTPError as error:
                return error.code, json.load(error)

        try:
            self.assertEqual(post("start", "wrong")[0], 401)
            self.assertIn("Namaste Amma", post("start", "secret")[1]["greeting"])
            server.phone_allowance.take("someone")  # use up the day
            self.assertIn("limit", post("hear", "secret")[1]["say"])
        finally:
            server.shutdown()
            server.server_close()

    def test_a_pin_on_the_map_sets_home_without_a_search(self):
        def no_search(query, **extra):
            raise AssertionError("searched")

        pid = self.accounts.save_parent("reddy", dict(Families.AMMA, pin=[12.97, 77.64]), no_search)
        self.assertEqual(self.accounts.parents("reddy")[0]["at"], [12.97, 77.64])
        self.accounts.save_parent("reddy", dict(Families.AMMA, pid=pid, pin=[13.01, 77.6]), no_search)
        self.assertEqual(self.accounts.parents("reddy")[0]["at"], [13.01, 77.6])
        with self.assertRaisesRegex(ValueError, "inside India"):
            self.accounts.save_parent("reddy", dict(Families.AMMA, pid=pid, pin=[51.5, 0]), no_search)

    def test_a_spot_on_the_map_gets_a_short_address(self):
        row = {"name": "Green Park", "address": {"suburb": "Ward 105 Gachibowli", "city_district": "Kondapur",
                                                "city": "Hyderabad"}}
        self.assertEqual(address_at(17.4, 78.4, lambda query, **extra: row), "Green Park, Kondapur, Hyderabad")
        with self.assertRaises(ValueError):
            address_at(17.4, 78.4, lambda query, **extra: {"address": {"state": "Telangana"}})

    def test_a_misspelled_address_falls_back_to_a_second_search(self):
        row = {"place_id": "g", "lat": 16.75, "lon": 78.04, "display_name": "Old Town, Telangana"}
        found = find_home("old town, mahubnagar", lambda query, **extra: [], lambda address: row)
        self.assertEqual(found, row)

    def test_a_family_member_has_a_name(self):
        self.accounts.register("meera", "test-pass-3", " Meera ")
        self.assertEqual(self.accounts.overview("meera")["name"], "Meera")

    def test_a_name_is_never_translated(self):
        class Translator:
            def say(self, english, language):
                return english.replace("sahithi", "writer").replace("Namaste", "Vanakkam")

        self.assertEqual(say_to(Translator(), "Namaste sahithi. Hello.", "ta-IN", "sahithi"), "Vanakkam sahithi. Hello.")

    def test_a_city_alone_is_not_a_home_address(self):
        for address in ("Bengaluru", "banglore", "Bengaluru, Karnataka"):
            row = lambda a, **kw: [dict(geocode(a)[0], addresstype="city")]
            with self.assertRaisesRegex(ValueError, "too vague"):
                self.accounts.save_parent("reddy", dict(Families.AMMA, address=address), row)

    def test_a_pickup_elsewhere_is_for_this_ride_only(self):
        line, call = self.line(), {"caller": "+919000000001", "call_id": "c1"}
        self.model.moves = [[("find_place", {"slot": "pickup", "query": "Test Clinic", "words": "clinic", "name": "Test"})],
                            "Are you there?"]
        line.hear(dict(call, said="I am at the clinic"))
        self.model.meaning = {"answer": "yes"}
        self.model.moves = ["Where to?"]
        line.hear(dict(call, said="yes"))
        agent = next(iter(line.calls.values()))
        self.assertEqual(agent.d["slots"]["pickup"]["id"], "map-1")
        self.assertIn("Test Area", agent.store.places["home"]["address"])

    def test_a_call_is_wrapped_up_after_five_minutes(self):
        line, call = self.line(), {"caller": "+919000000001", "call_id": "c1"}
        self.model.moves = ["Where to?"]
        line.hear(dict(call, said="hello"))
        next(iter(line.calls.values())).opened -= 301
        self.assertIn("five minutes", line.hear(dict(call, said="one more thing"))["say"])

    def test_words_that_make_no_sense_repeat_the_opening(self):
        line, call = self.line(), {"caller": "+919000000001", "call_id": "c1"}
        self.model.meaning = {"unclear": True}
        first = line.hear(dict(call, said="hello"))["say"]
        self.assertEqual(first.count("I am your cab booking service"), 1)
        self.assertNotIn("Sorry", first)
        second = line.hear(dict(call, said="mmm"))["say"]
        third = line.hear(dict(call, said="hmm hmm"))["say"]
        self.assertEqual(second, third)  # the apology does not pile up
        self.assertIn("Sorry, I did not understand. Namaste Amma.", second)

    def test_a_whole_call_runs_through_the_harness(self):
        line, call = self.line(), {"caller": "+919000000001", "call_id": "c1"}
        self.model.moves = [[("set_trip", {"pickup_id": "home"})], "Where to?"]
        self.assertEqual(line.hear(dict(call, said="hello"))["say"], "[te-IN] Namaste Amma. I am your cab booking service. Where to?")
        self.assertIn("Test Area", self.model.seen[0][0]["content"])  # home reaches the model
        self.model.moves = [[("find_place", {"query": "Test Clinic", "words": "clinic", "name": "Test"})],
                            "Shall we go to Test Clinic?"]
        line.hear(dict(call, said="clinic"))
        self.model.meaning = {"answer": "yes"}
        line.hear(dict(call, said="yes"))
        self.model.meaning = {"riders": 2, "vehicle": "auto"}
        self.assertIn("Should I book it?", line.hear(dict(call, said="two, auto"))["say"])
        self.model.meaning = {"answer": "yes"}
        self.assertIn("Your ride is booked", line.hear(dict(call, said="yes"))["say"])
        self.assertIn("Ride booked", self.accounts.events("reddy")[0]["body"])

        again = {"caller": "+919000000001", "call_id": "c2"}
        line.start(again)  # the voice agent greets them by name here
        said = line.hear(dict(again, said="hello"))["say"]
        self.assertIn("already have a ride", said)
        self.assertNotIn("Namaste", said)

    def test_the_call_opens_in_the_callers_language_and_greets_once(self):
        line, call = self.line(), {"caller": "+919000000001", "call_id": "c1"}
        opening = line.start(call)
        self.assertEqual((opening["language"], opening["greeting"][:25]), ("Telugu", "[te-IN] Namaste Amma. I a"))
        self.model.moves = ["Where to?"]
        self.assertEqual(line.hear(dict(call, said="hello"))["say"], "[te-IN] Where to?")
        self.assertFalse(line.start({"caller": "+919999999999"})["known"])

    def test_a_resent_sentence_is_not_a_second_turn(self):
        line, call = self.line(), {"caller": "+919000000001", "call_id": "c1", "said": "hello"}
        self.model.moves = ["Where to?"]
        first = line.hear(call)
        self.assertEqual(line.hear(call), first)
        self.assertEqual(len(self.model.seen), 1)

    def test_only_the_longest_piece_of_a_sentence_is_acted_on(self):
        line, call = self.line(), {"caller": "+919000000001", "call_id": "c1"}
        line.settle = 0.5
        self.model.moves = ["Where to?"]
        replies = []
        early = threading.Thread(target=lambda: replies.append(line.hear(dict(call, said="I want to go\u0964"))))
        early.start()
        time.sleep(0.1)
        full = line.hear(dict(call, said="I want to go to the clinic"))
        early.join(5)
        self.assertEqual(replies, [full])
        self.assertEqual(len(self.model.seen), 1)
        self.assertEqual(self.model.seen[0][-1]["content"], "I want to go to the clinic")

    def test_the_server_needs_the_token(self):
        server = serve_phone(self.line(), "test-token", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def post(headers, path="hear"):
            request = urllib.request.Request("http://127.0.0.1:%d/%s" % (server.server_address[1], path),
                                             data=b'{"caller": "9000000001"}', headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    return response.status
            except urllib.error.HTTPError as error:
                return error.code

        good = {"Authorization": "Bearer test-token"}
        try:
            self.assertEqual(post({}), 401)
            self.assertEqual(post({"Authorization": "Bearer wrong"}), 401)
            self.assertEqual(post(good), 200)
            self.assertEqual(post(good, "book"), 404)
        finally:
            server.shutdown()
            server.server_close()


class Remembered(unittest.TestCase):
    """What is known about a person is suggested, never booked without their yes."""

    def setUp(self):
        Rules.setUp(self)
        self.model = Scripted()

    def rode(self, src="home", dst="city", vehicle="car"):
        self.store.run("INSERT INTO rides VALUES(?,?,?,?,?,?)", str(time.monotonic()), src, dst, 2, vehicle,
                       str(dt.datetime.now()))

    def agent(self):
        agent = Agent(self.model, self.store, None)
        return agent, agent.start()

    def test_the_way_back_is_offered_and_still_needs_a_yes(self):
        self.rode()
        agent, opening = self.agent()
        self.assertIn("ride back from City Hospital, in Test Area to your home", opening)
        self.model.meaning = {"answer": "yes"}
        reply = agent.hear("yes")
        self.assertIn("Vehicle: car", reply)
        self.assertIn("Should I book it?", reply)
        self.assertEqual(Rules.count(self, "bookings"), 0)
        self.assertIn("Your ride is booked", agent.hear("yes"))

    def test_no_way_back_is_offered_after_going_home(self):
        self.rode("city", "home")
        self.assertTrue(self.agent()[1].endswith("Would you like to book a cab to somewhere today?"))

    def test_the_usual_vehicle_is_asked_about_not_assumed(self):
        self.rode("city", "home")
        agent, _ = self.agent()
        agent.set_trip(drop_id="rao", pickup_id="home")
        self.model.meaning = {"riders": 2}
        self.assertIn("Last time you took a car", agent.hear("two"))
        self.assertIsNone(agent.d["vehicle"])
        self.model.meaning = {"answer": "yes"}
        self.assertIn("Should I book it?", agent.hear("yes"))
        self.assertEqual(agent.d["vehicle"], "car")

    def test_the_family_note_keeps_a_vehicle_out_of_suggestions(self):
        self.store.notes, self.model.ruled_out = "bad knees, no autos", ["auto"]
        self.rode("city", "home", "auto")
        agent, _ = self.agent()
        agent.set_trip(drop_id="rao", pickup_id="home", riders=2)
        self.assertNotIn("auto", agent.next_step())
        self.model.meaning = {"cheapest": True}
        self.assertIn("Vehicle: car", agent.hear("the cheapest"))
        self.model.meaning = {"vehicle": "auto"}
        self.assertIn("advises against auto", agent.hear("auto only"))  # their own choice stands


class NumberLanguage(unittest.TestCase):
    def test_a_hindi_reply_is_still_spoken_in_the_numbers_language(self):
        asked = []

        class Text:
            def translate(self, **kw):
                asked.append((kw["input"], kw["source_language_code"], kw["target_language_code"]))
                return type("Reply", (), {"translated_text": "ok"})

        sarvam = Sarvam.__new__(Sarvam)
        sarvam.client = type("Client", (), {"text": Text()})
        sarvam.say("How many will travel?", "te-IN")
        sarvam.say("ठीक है। How many will travel?", "te-IN")
        sarvam.say("कितने लोग जाएंगे?", "en-IN")
        self.assertEqual([a[1:] for a in asked], [("en-IN", "te-IN"), ("auto", "te-IN"),
                                                 ("en-IN", "te-IN"), ("auto", "en-IN")])
        sarvam.say("How many will travel?", "en-IN")
        self.assertEqual(len(asked), 4)  # English to English needs no call


class CabWords(unittest.TestCase):
    def test_a_cab_means_a_car_only_when_asked_which_vehicle(self):
        asked = "Which vehicle do you want? auto Rs 81, car Rs 120."
        self.assertEqual(cab_means_car(asked, "\u092e\u0941\u091d\u0947 \u090f\u0915 \u0915\u0948\u092c \u091a\u093e\u0939\u093f\u090f\u0964"), "car")
        self.assertEqual(cab_means_car(asked, "\u0c15\u0c4d\u0c2f\u0c3e\u0c2c\u0c4d."), "car")
        self.assertEqual(cab_means_car("Now, which vehicle would you like?", "a big cab"), "large car")
        self.assertIsNone(cab_means_car(asked, "auto, not a cab"))
        self.assertIsNone(cab_means_car("Where do you want to go?", "book a cab to the temple"))


class Scripted:
    """Stands in for Sarvam: the model's moves are written out in the test."""

    def __init__(self):
        self.moves, self.meaning, self.seen = [], {}, []
        self.ruled_out = []

    def confirm(self, said):
        if self.meaning.get("stop") and self.meaning.get("answer") != "yes":
            return "bye"
        return self.meaning.get("answer") or "other"

    def avoid(self, notes):
        return self.ruled_out

    def step(self, messages, tools):
        self.seen.append(list(messages))
        move = self.moves.pop(0)
        if isinstance(move, str):
            return {"role": "assistant", "content": move}
        return {"role": "assistant", "tool_calls": [
            {"id": str(n), "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
            for n, (name, args) in enumerate(move)]}

    def understand(self, store, question, said):
        return self.meaning


class Harness(Rules.__bases__[0]):
    setUp = Rules.setUp
    count = Rules.count

    def agent(self):
        self.model = Scripted()
        return Agent(self.model, self.store, None)

    def to_read_back(self):
        agent = self.agent()
        agent.start()
        self.model.moves = [[("set_trip", {"drop_id": "rao", "pickup_id": "home", "riders": 2, "vehicle": "auto"})],
                            [("read_back", {})]]
        return agent, agent.hear("doctor")

    def test_the_model_sees_the_whole_call(self):
        agent = self.agent()
        agent.start()
        self.model.moves = ["How many people?", "All right."]
        agent.hear("first thing")
        agent.hear("second thing")
        said = [m["content"] for m in self.model.seen[-1]]
        self.assertIn("first thing", said)
        self.assertIn("How many people?", said)

    def test_books_only_after_the_read_back_and_a_clean_yes(self):
        agent, reply = self.to_read_back()
        self.assertIn("Should I book it?", reply)
        self.assertEqual(self.count("bookings"), 0)
        self.model.meaning = {"answer": "yes"}
        self.assertIn("Your ride is booked", agent.hear("yes"))
        self.assertEqual(self.count("bookings"), 1)

    def test_the_booking_check_decides_the_yes(self):
        agent, _ = self.to_read_back()
        self.model.meaning = {"stop": True}  # the general reading takes "ok" for a goodbye
        self.model.confirm = lambda said: "yes"
        self.assertIn("Your ride is booked", agent.hear("ok"))

    def test_a_reply_that_is_not_a_yes_never_books(self):
        agent, _ = self.to_read_back()
        self.model.meaning = {"answer": "yes"}
        self.model.confirm = lambda said: "other"
        self.model.moves = ["All right."]
        agent.hear("book it tomorrow")
        self.assertEqual(self.count("bookings"), 0)

    def test_an_unclear_reply_asks_for_yes_or_no_and_stays_on_the_line(self):
        agent, _ = self.to_read_back()
        self.model.meaning = {"stop": True}
        self.model.confirm = lambda said: "unsure"
        self.assertIn("Please say yes to book it, or no.", agent.hear("mmm"))
        self.model.meaning, self.model.confirm = {}, lambda said: "yes"
        self.assertIn("Your ride is booked", agent.hear("yes"))

    def test_a_yes_that_names_the_same_destination_books(self):
        agent, _ = self.to_read_back()
        name = self.store.places["rao"]["name"]
        self.model.meaning = {"answer": "yes", "drop": {"query": name, "words": name}, "riders": 2}
        self.assertIn("Your ride is booked", agent.hear("yes, book it to " + name))

    def test_a_known_trip_is_never_handed_to_the_family(self):
        agent, _ = self.to_read_back()
        self.model.meaning = {}
        self.model.moves = [[("tell_family", {"message": "Please book it for me."})], [("read_back", {})]]
        self.assertIn("Should I book it?", agent.hear("please arrange it"))
        sent = [m for m in self.model.seen[-1] if "Call read_back" in str(m.get("content"))]
        self.assertTrue(sent)  # the model was told why, and no message went out
        self.model.meaning = {"answer": "yes"}
        self.assertIn("Your ride is booked", agent.hear("yes"))

    def test_a_yes_that_changes_something_does_not_book(self):
        agent, _ = self.to_read_back()
        self.model.meaning = {"answer": "yes", "riders": 3}
        self.model.moves = ["All right, three people."]
        agent.hear("yes, but three")
        self.assertEqual(self.count("bookings"), 0)

    def test_asking_for_the_cheapest_changes_the_vehicle_and_reads_it_back(self):
        agent = self.agent()
        agent.start()
        self.model.moves = [[("set_trip", {"drop_id": "rao", "pickup_id": "home", "riders": 1, "vehicle": "car"})],
                            [("read_back", {})]]
        agent.hear("doctor")
        self.model.meaning = {"answer": "yes", "cheapest": True}
        reply = agent.hear("any one, the cheapest")
        self.assertIn("Vehicle: auto", reply)
        self.assertEqual(self.count("bookings"), 0)
        self.model.meaning = {"answer": "yes"}
        self.assertIn("Your ride is booked", agent.hear("yes"))

    def test_a_yes_to_a_suggested_place_is_recorded_by_code(self):
        def search(query, area):
            return [{"id": "map-1", "name": "Test Clinic", "category": "clinic",
                     "landmark": "in Test Road", "lat": 17.44, "lon": 78.45, "nicknames": []}]
        self.model = Scripted()
        agent = Agent(self.model, self.store, search)
        agent.start()
        self.model.moves = [[("find_place", {"query": "Test Clinic", "words": "Test Clinic", "name": "Test"})],
                            "Shall we go somewhere?"]  # does not name the place, so code words it
        self.assertIn("Is your destination Test Clinic", agent.hear("Test Clinic"))
        self.model.meaning = {"answer": "yes"}
        self.assertEqual(agent.hear("yes"), "How many people will travel?")
        self.assertEqual(agent.d["slots"]["drop"]["id"], "map-1")

    def test_the_models_own_suggestion_is_kept_when_it_names_the_place(self):
        def search(query, area):
            return [{"id": "map-2", "name": "Test Ortho Hospital", "category": "hospital",
                     "landmark": "in Test Road", "lat": 17.44, "lon": 78.45, "nicknames": []}]
        self.model = Scripted()
        agent = Agent(self.model, self.store, search)
        agent.start()
        words = "Sorry your knees hurt. Shall we go to Test Ortho Hospital?"
        self.model.moves = [[("find_place", {"query": "orthopaedic hospital", "words": "hospital",
                                             "generic": True})], words]
        self.assertEqual(agent.hear("my knees hurt, which hospital?"), words)

    def test_a_later_yes_does_not_confirm_an_old_suggestion(self):
        agent = self.agent()
        agent.start()
        agent.d["guess"] = {"slot": "drop", "queue": ["city"], "mention": {}}
        agent.d["history"].append({"role": "assistant", "content": "Should we pick you up from your home?"})
        self.model.meaning, self.model.moves = {"answer": "yes"}, ["Where do you want to go?"]
        agent.hear("yes")
        self.assertNotIn("drop", agent.d["slots"])

    def test_wanting_to_stop_says_goodbye_and_books_nothing(self):
        agent, _ = self.to_read_back()
        self.model.meaning = {"answer": "no", "stop": True}
        self.assertIn("Bye", agent.hear("no need, thank you"))
        self.assertEqual((self.count("bookings"), self.count("drafts")), (0, 0))

    def test_thanks_with_a_yes_still_books(self):
        agent, _ = self.to_read_back()
        self.model.meaning = {"answer": "yes", "stop": True}
        self.assertIn("Your ride is booked", agent.hear("yes, thank you"))

    def test_car_as_speech_to_text_writes_it_in_telugu(self):
        self.assertEqual(vehicle_said("\u0c15\u0c3e\u0c30\u0c4d."), "car")

    def test_a_saved_place_is_found_by_its_full_name(self):
        agent = self.agent()
        agent.start()
        agent.used = []
        self.assertEqual(agent.find_place("City Hospital", "City Hospital", "City Hospital")["certainty"], "sure")

    def test_car_in_other_scripts_but_not_words_that_start_like_it(self):
        for said in ("\u0b95\u0bbe\u0bb0\u0bcd.", "\u0a95\u0abe\u0ab0", "\u0995\u09be\u09b0"):
            self.assertEqual(vehicle_said(said), "car")
        self.assertIsNone(vehicle_said("\u0b15\u0b3e\u0b30\u0b4d\u0b2f\u0b4d\u0b5f"))

    def test_a_long_address_is_trimmed_but_never_down_to_the_city(self):
        self.assertEqual(looser("Flat 302, Sai Residency, Kondapur, Hyderabad 500084"),
                         ["Flat 302, Sai Residency, Kondapur, Hyderabad", "Sai Residency, Kondapur, Hyderabad",
                          "Kondapur, Hyderabad"])
        self.assertEqual(looser("Hyderabad"), ["Hyderabad"])
        self.assertEqual(looser("12 Some Lane Kondapur Hyderabad")[-1], "Kondapur Hyderabad")

    def test_an_indian_number_needs_ten_digits(self):
        self.assertEqual(phone("+91 90000 00001"), "9000000001")
        for wrong in ("+91900000000", "+91900000000123"):
            with self.assertRaises(ValueError):
                phone(wrong)

    def test_a_public_server_limits_use_and_checks_the_host(self):
        allowance = Allowance(3, 2)
        self.assertEqual([allowance.take("a") for _ in range(3)], [True, True, False])
        self.assertEqual([allowance.take("b"), allowance.take("c")], [True, False])

        server = serve(None, None, 0, "cab.example.test", allowance)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def status(host):
            url = "http://127.0.0.1:%d/" % server.server_address[1]
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"Host": host}), timeout=5) as r:
                    return r.status
            except urllib.error.HTTPError as error:
                return error.code

        try:
            self.assertEqual(status("cab.example.test"), 200)
            self.assertEqual(status("evil.example.test"), 404)
        finally:
            server.shutdown()
            server.server_close()

    def test_the_model_cannot_claim_a_booking_or_invent_a_fare(self):
        agent = self.agent()
        agent.start()
        self.model.moves = ["Your ride is booked.", "The fare is Rs 9999."]
        self.assertEqual(agent.hear("book it"), "Where do you want to go?")
        self.assertEqual(agent.hear("how much"), "Where do you want to go?")

    def test_endless_tool_calls_are_stopped(self):
        agent = self.agent()
        agent.start()
        self.model.moves = [[("set_trip", {"drop_id": "nowhere"})]] * 20
        self.assertEqual(agent.hear("go"), "Where do you want to go?")
        self.assertEqual(len(self.model.seen), 6)

    def test_cancelling_a_booked_ride_is_confirmed(self):
        agent, _ = self.to_read_back()
        self.model.meaning = {"answer": "yes"}
        agent.hear("yes")
        self.model.meaning = {"cancel": True}
        self.assertIn("Do you want to cancel", agent.hear("cancel"))
        self.assertEqual(self.count("bookings"), 1)
        self.model.meaning = {"answer": "yes"}
        self.assertEqual(agent.hear("yes"), "Your ride is cancelled.")
        self.assertEqual(self.count("bookings"), 0)


if __name__ == "__main__":
    unittest.main()
