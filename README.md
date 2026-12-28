# Voice cab booking for elderly parents

Built for the Sarvam Year-End Hackathon.

A parent says where to go in their own language and their own words
("monna poina doctor daggariki vellali": take me to the doctor I saw the other day).
The app works out the place, reads the trip back, and books only after a clear yes.

**This is a prototype. Rides, drivers and fares are mock. No cab is ever booked.**

**Try it live:** https://sarvam-voice-cab.onrender.com/ (mock rides; the first load can take a minute).
Create your own test account with made-up details; the free host forgets them after it sleeps.

**Demo video:** https://youtu.be/54wJ_rwAWv4 (the web app in Telugu, recorded without sound)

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
  Bengali, Gujarati, Punjabi and Odia. Replies use the parent's language.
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

**Personal, but only as suggestions**

- Greets the parent by the name the family entered.
- Within a day of a ride, offers the way back, unless that ride already ended at home.
- Asks whether to take the usual vehicle again.
- Reads the family's note ("bad knees, no autos") and stops suggesting that vehicle.

**Family admin (demo sign-in only)**

- One family account adds its parents: name, relation, phone numbers (more than one), language,
  home address and notes. Parents never need a password.
- A caller is recognised by phone number, which loads their language, home, places and nicknames.
- Each parent is a card, with the people to notify (you, your husband) kept inside it.
- Search parents by name or relationship.
- After booking, **Track ride** opens a simulated map of the cab. The link works without signing in,
  so it can be passed on, and stops working after 2 hours.
- Each parent has a History tab with their calls, rides, cancellations and requests for help.
- Each parent's memory is separate, and one number can belong to only one parent.

## Sarvam products used

| Step | Product |
|---|---|
| Speech to text | Saaras v4 |
| Understanding what was said | Sarvam 105B (`sarvam-105b-conversations`) |
| Translating replies | Mayura v1 |
| Text to speech | Bulbul v3 |
| Real phone calls | Sarvam Voice Agents (answers the call, hears and speaks, calls our tools) |

The language model has no tool that books. Only the code books, after its own read-back gets a
clear yes. Code also checks cancels, fares and places, and stops a turn after 6 model calls.

## How it works

On a phone call there are two agents with separate jobs. Sarvam's voice agent does the talking.
Our code does the deciding.

```mermaid
flowchart TD
    P([Parent calls and speaks in their own language])
    subgraph S[Sarvam cloud]
        A[Voice agent: turns speech into text and speaks replies]
    end
    subgraph O[Our code, reached through a tunnel]
        H[hear tool in phone_api.py]
        U[Sarvam 105B: what did they mean?]
        C{Code: a clear yes to the read-back?}
        B[Code books the mock ride and notes it for the family]
        G[Sarvam 105B with tools: find places, record the trip, read it back]
        T[Mayura: translate the reply]
        M[(Memory: home, places, past rides, family notes)]
    end
    P <--> A
    A -- what they said, and the caller's number --> H
    H --> U --> C
    C -- yes --> B --> T
    C -- no --> G --> T
    M <--> G
    T -- words to speak --> A
```

The web app needs no voice agent. It uses the same harness:

    microphone -> Saaras -> harness -> Mayura -> Bulbul -> speaker

## Run

You need Python 3.9 or later, a Sarvam API key, and Chrome or Safari for the microphone.

    python3 -m pip install sarvamai
    echo "SARVAM_API_KEY=your-key" > .env
    python3 voice.py          # open http://localhost:8000

Then create a family account, add a parent under **Family (admin)**, and under **Call** enter
their number to try a call.

Optional: add `GOOGLE_PLACES_API_KEY=your-key` to `.env` for Google Places search.

Typed mode, after adding a parent on the page:

    python3 cab.py --user reddy --phone 9000000001                       # "cut" drops the call
    python3 cab.py --user reddy --phone 9000000001 --forget "bp doctor"  # remove a learned nickname

Tests (no API calls):

    python3 -m unittest test_cab

## Put it online (Render)

Create a **Web Service** on [Render](https://render.com) from this repo, with:

| Setting | Value |
|---|---|
| Build command | `pip install -r requirements.txt` |
| Start command | `python -u voice.py` |
| Environment | `SARVAM_API_KEY` (type it in Render, never commit it) |

On a public host the app uses HTTPS-only sign-in cookies and allows 200 spoken turns a day,
50 per family (`CAB_DAILY_TURNS`, `CAB_FAMILY_TURNS`).

On Render's free plan the app sleeps after 15 minutes without visitors, takes about a minute
to wake, and **forgets all accounts and parents** when it does. Use made-up details.

With `GOOGLE_MAPS_BROWSER_KEY` set (Maps JavaScript API and Places API (New), limited to your site), home is picked
on a Google map with search suggestions. The key is visible to the web page, so use a separate, restricted one.

With `GOOGLE_PLACES_API_KEY` set, a home address the free map cannot find is also sent to Google.

## Real phone calls (in progress)

Set `CAB_PHONE_NUMBER` to show the number to signed-in families on the Call tab.

The hosted app can answer calls too. Set `AGENT_TOKEN` in Render, and point the voice agent's `start` and
`hear` tools at `/phone/start` and `/phone/hear`, sending it as a bearer token. Callers must have their
number added on the same site. The server logs what callers say. Limits: 300 spoken turns a day, 80 per
caller (`CAB_PHONE_TURNS`, `CAB_CALLER_TURNS`).

A parent can ring a real number. As the call starts, the Sarvam voice agent asks `/start` for a
greeting in the caller's language, picked by their number. It then hears them and speaks, and `phone_api.py`
runs each turn through the same harness as the web app (see the diagram above).

The caller's number loads their language, home, places and nicknames. Setup, what has been tested
and what is still unreliable are in [SARVAM_AGENT.md](SARVAM_AGENT.md). Bookings have been
completed on real calls, but the line is still rough.

## Limits

- The hosted demo is on a free plan: it sleeps when unused and forgets accounts and parents.
- Sign-in is for the demo, not real authentication. Do not reuse a real password.
- In the web app a call is simulated by entering the number. Notifications are not sent by SMS.
- A real call passes through two agents (Sarvam's and ours), which can misquote or repeat a turn.
- Stored data is not encrypted.
- Fares use straight-line distance, not road distance.
- Web app speech has been tested with computer-generated audio. Real speech has only had short
  trial phone calls.

## Data and attribution

- What you say goes to Sarvam. Place search words and a rough area around home go to
  OpenStreetMap, and to Google for kinds of place or when the free map has no match. Home addresses go to
  OpenStreetMap when saved. Family phone numbers are stored on this computer. On a real call, Sarvam
  sees the caller's number and speech and sends them to this computer through a Cloudflare tunnel,
  and `phone_api.py` prints what was said and replied in its terminal.
- Map data &copy; OpenStreetMap contributors. Backup place results from Google Maps.
- Booked places are saved locally. Google limits storing Places data, so a real product
  should keep only the place ID.

## License

Copyright (c) 2026 psahithireddy. All rights reserved. See [LICENSE](LICENSE).
