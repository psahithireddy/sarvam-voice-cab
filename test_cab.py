"""Checks the booking rules without calling Sarvam."""
import unittest

from cab import Call, Store
from voice import Session


def said(answer=None, **kw):
    return dict(answer=answer, **kw)


def place(words, ids, generic=False, days_ago=None):
    return {"words": words, "places": ids, "generic": generic, "days_ago": days_ago}


class Rules(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")

    def count(self, table):
        return self.store.run("SELECT COUNT(*) FROM " + table)[0][0]

    def to_confirm(self, mention):
        call = Call(self.store)
        call.hear(said(drop=mention))
        call.hear(said(riders=2))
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
        session = Session(Fake(), self.store, None)
        first = session.start()["reply"]
        again = session.turn(b"")["reply"]
        self.assertEqual(asked, ["unknown", "te-IN"])
        self.assertEqual(again, "Sorry, I did not understand. " + first)
        self.assertEqual(self.count("bookings"), 0)

    def test_a_named_place_is_never_swapped_for_a_similar_one(self):
        call = Call(self.store)
        call.hear(said(drop=dict(place("City Hospital", ["city"]), name="City")))
        reply = call.hear(said(drop=dict(place("Apollo Hospital", ["city"]), name="Apollo")))
        self.assertIn("do not have Apollo", reply)
        self.assertNotIn("drop", call.d["slots"])
        self.assertIn("City Hospital", call.hear(said(drop=dict(place("City Hospital", ["city"]), name="City"))))

    def test_a_type_of_place_asks_between_all_of_them(self):
        reply = Call(self.store).hear(said(drop=place("temple", ["temple"], True)))
        self.assertIn("Is your destination", reply)

    def test_new_place_is_searched_read_back_and_saved(self):
        def search(query, area):
            return [{"id": "map-1", "name": "Test Clinic", "category": "clinic",
                     "landmark": "in Test Road", "x": 4, "y": 0, "nicknames": []}]
        call = Call(self.store, search)
        mention = dict(place("Test Clinic", []), name="Test")
        self.assertIn("Test Clinic", call.hear(said(drop=mention)))
        self.assertEqual(self.count("places"), 0)
        call.hear(said("yes"))
        call.hear(said(riders=2))
        call.hear(said(vehicle="auto"))
        call.hear(said("yes"))
        self.assertEqual(self.count("places"), 1)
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


if __name__ == "__main__":
    unittest.main()
