# Voice cab booking for elderly parents

Built for the Sarvam Year-End Hackathon.

A parent says where to go in their own language and their own words
("monna poina doctor daggariki vellali": take me to the doctor I saw the other day).
The app works out the place, reads the trip back, and books only after a clear yes.

**This is a prototype. Rides, drivers and fares are mock. No cab is ever booked.**

## Features

**Conversation**

- Every turn, Sarvam 105B sees the whole call and uses tools to search places and record the trip,
  so you can correct yourself or ask "how much is the auto?" in the middle.
- Plain answers (yes, how many people, which vehicle) are also recorded by code, and places from
  the map are offered one at a time.
- `CAB_FLOW=steps python3 voice.py` runs the older fixed-step flow.

**Talking to it**

- Tap-to-talk web page with spoken replies, plus a typed mode in the terminal.
- 11 language choices: Telugu, Hindi, English, Tamil, Kannada, Malayalam, Marathi,
  Bengali, Gujarati, Punjabi and Odia. Replies use the profile's default language.
- Listens with language detection, and listens again in the default language if it
  detects a different one.
- If it does not understand, it says so and asks the same question again.

**Finding the place**

- Live search of real places in India, within 50 km of home first. No preloaded list.
- With a Google key, a kind of place ("orthopaedic hospital", "pharmacy") is searched on Google
  Places first; named places use OpenStreetMap, with Google as the backup.
- Understands a need ("my knees hurt") and suggests the kind of place that helps. It does not
  diagnose, and tells them to call 108 for serious symptoms.
- Remembers nicknames and places from earlier bookings ("BP doctor").
- Understands past visits ("the doctor I saw the other day") using trip history.
- When unsure, asks by name and landmark. After 3 misses it notes that the family
  should help.
- A place asked for by name is never swapped for a similar one.

**Booking safely**

- Confirms whether the pickup is from home, or asks where to pick up.
- Asks how many people, then offers the vehicles that fit, with fares.
- Reads back pickup, destination, passengers, vehicle and fare before booking.
- A booked ride can be cancelled by saying so, and cancelling is confirmed aloud.
- A call cut in the middle can be resumed within 15 minutes.
- Mentions a ride booked in the last 2 hours before starting another.

**Profiles (demo sign-in only)**

- An ID and password, a default language and a home address for each person.
- Each profile has its own places, nicknames, trips and bookings.
- The family can list bookings and messages, and remove a learned nickname.

## Sarvam products used

| Step | Product |
|---|---|
| Speech to text | Saaras v4 |
| Understanding what was said | Sarvam 105B (`sarvam-105b-conversations`) |
| Translating replies | Mayura v1 |
| Text to speech | Bulbul v3 |

The language model has no tool that books. Only the code books, after its own read-back gets a
clear yes. Code also checks cancels, fares and places, and stops a turn after 6 model calls.

## How it works

    speech -> Saaras -> code checks -> Sarvam 105B + tools -> Mayura -> Bulbul -> speech
                             |                  |
                          booking      memory (SQLite) and map search

## Run

You need Python 3.9 or later, a Sarvam API key, and Chrome or Safari for the microphone.

    python3 -m pip install sarvamai
    echo "SARVAM_API_KEY=your-key" > .env
    python3 voice.py          # open http://localhost:8000 and create a profile

Optional: add `GOOGLE_PLACES_API_KEY=your-key` to `.env` for the backup search.

Typed mode and family view:

    python3 cab.py --register amma te-IN "Kondapur, Hyderabad"
    python3 cab.py --user amma                        # type as the parent; "cut" drops the call
    python3 cab.py --user amma --family               # bookings, messages, learned nicknames
    python3 cab.py --user amma --forget "bp doctor"   # remove a learned nickname

Tests (no API calls):

    python3 -m unittest test_cab

## Limits

- Runs on one computer only. There is no hosted version.
- Sign-in is for the demo, not real authentication. Do not reuse a real password.
- Stored data is not encrypted.
- Fares use straight-line distance, not road distance.
- The family view is a terminal command; no message is actually sent to anyone.
- Speech has been tested with computer-generated audio, not yet with real speakers.

## Data and attribution

- What you say goes to Sarvam. Place search words and a rough area around home go to
  OpenStreetMap, and to Google only when the backup is used. The home address goes to
  OpenStreetMap when a profile is created.
- Map data &copy; OpenStreetMap contributors. Backup place results from Google Maps.
- Booked places are saved locally. Google limits storing Places data, so a real product
  should keep only the place ID.

## License

Copyright (c) 2026 psahithireddy. All rights reserved. See [LICENSE](LICENSE).
