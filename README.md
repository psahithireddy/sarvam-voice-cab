# Voice cab booking for elderly parents

**A parent rings an ordinary phone number, says where to go in their own language, and gets a cab booked.
No app, no typing, no smartphone needed.** Their family sets it up once.

Built for the Sarvam Year-End Hackathon.

Real phone calls, real places and a complete booking by voice. Only the driver, ride and fare are simulated.

<p>
  <img src="docs/first-screen.jpg" width="250" alt="First screen: book a cab by just talking">
  <img src="docs/family-history.jpg" width="250" alt="The family sees the parent's booked ride and its progress">
  <img src="docs/track-ride.jpg" width="250" alt="Tracking the ride on a map">
</p>

*Screens with made-up people and rides.*

## A real call

From a phone call to the line, in Telugu (trimmed; the ride is mock).

| Who | Said | In English |
|---|---|---|
| Line | నమస్తే Preethi. … ఈ రోజు ఎక్కడికైనా cab book చేసుకోవాలనుకుంటున్నారా? | Hello Preethi. … Would you like to book a cab anywhere today? |
| Parent | అవును, నా కళ్ళల్లో చాలా నొప్పిగా ఉంది. దగ్గర ఉన్న ఏదైనా ఐ ఆసుపత్రి బుక్ చేయాలా? | Yes, my eyes hurt a lot. Can you book any eye hospital nearby? |
| Line | … Ram Reddy Lions Eye Hospital ఉంది. అక్కడికి వెళ్లాలనుకుంటున్నారా? | There is Ram Reddy Lions Eye Hospital. Do you want to go there? |
| Parent | అవును, అక్కడ బాగుంటుంది, అక్కడికి బుక్ చేయండి. | Yes, that's good, book it. |
| Line | ఎంతమంది travel చేస్తారు? | How many people are travelling? |
| Parent | ఒక్కదాన్నే. | Just me. |
| Line | … మీకు auto కావాలా, car కావాలా, లేక large car కావాలా? | … Would you like an auto, a car or a large car? |
| Parent | ఇంటి నుండి పికప్ చేసుకోండి, ఆటో కావాలి. | Pick me up from home. I want an auto. |
| Line | … Fare: 49 rupees. Book చేయమంటారా? | (reads the trip back) … Fare: 49 rupees. Shall I book it? |
| Parent | బుక్ చేయండి. | Book it. |
| Line | మీ ride book అయిపోయింది. మీ driver Suresh 7 minutes-లో వస్తారు. … | Your ride is booked. Your driver Suresh will arrive in 7 minutes. … |

## How a family uses it

1. **Register them.** Create a family account and add your parent's phone number, language and home.
2. **Share one number.** It is shown after you sign in. Save it on their phone.
3. **They just call.** "I want to go to the eye hospital." The line suggests a place, asks how many people and
   which vehicle, reads the trip back, and books only after a yes.

## What sets it apart

- **Find a place by talking.** No need to know its name or address: "my eyes hurt" gets a real hospital nearby
  suggested, and the trip is booked from the same conversation.
- **Remembers their pattern.** "The doctor from the day before yesterday" (Telugu "monna") finds that place in
  their past rides. After a ride it offers the way back, and it asks about the usual vehicle.
- **Speaks their way.** It greets them by name in their own language, understands everyday mixed speech
  ("cab book చేయండి"), and respects the family's note ("bad knees, no autos").

## Try it

- **Live:** https://sarvam-voice-cab.onrender.com/ (mock rides; the first load can take a minute).
  Create your own account with made-up details; the free host forgets them when it restarts or sleeps.
- **Demo video:** https://youtu.be/2X8G_ZxqHtU
- **Longer walkthrough:** https://youtu.be/kiYcex4mGZA (family setup, then a real phone call in Telugu from 3:23)
- **By phone:** sign in, add the number you will call from under **Family**, then use **Place real call** on the
  **Call** tab. **Call via app** tries the same conversation in the browser.

## Features

**Conversation**

- Every turn, Sarvam 105B sees the whole call and uses tools to search places and record the trip,
  so you can correct yourself or ask "how much is the auto?" in the middle.
- Plain answers (yes, how many people, which vehicle) are also recorded by code, and places from
  the map are offered one at a time.
- `CAB_FLOW=steps python3 voice.py` runs the older fixed-step flow.

**Talking to it**

- A real phone number, answered by a Sarvam voice agent. A call ends after 5 minutes.
- A web page that stands in for the phone: tap once, it sends when you pause, and replies aloud. There is also a
  typed mode in the terminal.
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
- Asks how many people, then offers the vehicles that fit, with fares. Asked which vehicle, "a cab" means a car.
- Reads back pickup, destination, passengers, vehicle and fare before booking.
- A separate Sarvam 105B check reads the answer to "Should I book it?" in any language: "ok" or "do it" books,
  "tomorrow" does not, and only a goodbye ends the call. If it cannot tell, it asks for yes or no.
  (69 typed phrases across the 11 languages were all judged correctly; misheard speech can still go wrong.)
- A booked ride can be cancelled by saying so, and cancelling is confirmed aloud.
- A call cut in the middle can be resumed within 15 minutes.
- Mentions a ride booked in the last 2 hours before starting another.
- A trip that is fully known is never just passed to the family: it is read back to be confirmed.

**Personal, but only as suggestions**

- Greets the parent by the name the family entered.
- Within a day of a ride, offers the way back, unless that ride already ended at home.
- Asks whether to take the usual vehicle again.
- Reads the family's note ("bad knees, no autos") and stops suggesting that vehicle.

**Family admin (demo sign-in only)**

- One family account adds its parents: name, relation, phone numbers (more than one), language,
  home address and notes. Parents never need a password.
- A caller is recognised by phone number, which loads their language, home, places and nicknames.
- Home is picked on a map: search suggestions, then drag or tap the pin.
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
| Judging the yes to booking | Sarvam 105B |
| Real phone calls | Sarvam Voice Agents (answers the call, hears and speaks, calls our tools) |

The language model has no tool that books. Only the code books, after its own read-back gets a
clear yes (a model reads the answer; the code decides). Code also checks cancels, fares and places, and stops a turn after 6 model calls.

## How it works

On a phone call there are two agents with separate jobs. Sarvam's voice agent does the talking.
Our code does the deciding.

```mermaid
flowchart TD
    P([Parent calls and speaks in their own language])
    subgraph S[Sarvam cloud]
        A[Voice agent: turns speech into text and speaks replies]
    end
    subgraph O[Our server on Render]
        H["/phone/start and /phone/hear"]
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

Optional settings in `.env`:

| Name | What it adds |
|---|---|
| `GOOGLE_PLACES_API_KEY` | Google place search, and a backup for addresses the free map cannot find |
| `GOOGLE_MAPS_BROWSER_KEY` | Google map with suggestions for picking home. Needs Maps JavaScript API and Places API (New). The page can see this key, so use a separate one limited to your site |
| `CAB_PHONE_NUMBER` | The number shown to signed-in families |
| `AGENT_TOKEN` | Lets your voice agent call this server |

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

## Real phone calls

On a phone call there are two agents. Sarvam's voice agent hears and speaks; our server decides.

1. Set `AGENT_TOKEN` and `CAB_PHONE_NUMBER` on the server.
2. In the Sarvam voice agent, point a tool that runs when the call starts at `/phone/start`, and one that runs
   during the call at `/phone/hear`, both sending the token as a bearer token.
3. Attach the agent to your number as an inbound deployment.

The caller's number loads their language, home, places and nicknames, from the account added on the same site.
The server logs what callers say. Limits: 300 spoken turns a day, 80 per caller (`CAB_PHONE_TURNS`,
`CAB_CALLER_TURNS`). Full bookings have been completed on real calls, including in Telugu.

The agent's settings are described in [SARVAM_AGENT.md](SARVAM_AGENT.md), written for running the phone side on
your own computer with `phone_api.py` and a tunnel, which also still works.

## Limits

- Rides, drivers and fares are mock.
- The free host erases accounts, parents and history when it restarts or sleeps.
- Destinations are searched within 50 km of home.
- Speech on a phone line is sometimes misheard, especially short words and place names. The voice agent starts
  in one language and switches after hearing enough.
- A real call passes through two agents (Sarvam's and ours), which can misquote or repeat a turn.
- Sign-in is for the demo, not real authentication. Do not reuse a real password.
- Notifications are not sent by SMS. Stored data is not encrypted.
- Fares use straight-line distance, not road distance.

## Data and attribution

- What you say goes to Sarvam. On a real call, Sarvam sees the caller's number and speech and sends them to
  this server.
- Place search words and a rough area around home go to OpenStreetMap, and to Google for kinds of place or
  when the free map has no match. What you type in the home address box goes to Google (with a Maps key) or
  OpenStreetMap.
- Family phone numbers are stored on the server that runs the app.
- Map data &copy; OpenStreetMap contributors. Maps and backup place results from Google Maps.
- Booked places are saved. Google limits storing Places data, so a real product should keep only the place ID.

## License

Copyright (c) 2026 psahithireddy. All rights reserved. See [LICENSE](LICENSE).
