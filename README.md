# Voice cab booking for parents (Sarvam Year-End Hackathon)

A parent says where to go in their own words ("monna poina doctor"), and the app
works out the place from past trips, nicknames and landmarks.

**Status:** prototype with typed and tap-to-talk modes. Rides, drivers and fares are mock. No places are preloaded: they are searched live
within 50 km of home, nearest first, and remembered once a ride is booked.
Map data (c) OpenStreetMap contributors. If it has no match nearby and
`GOOGLE_PLACES_API_KEY` is set in `.env`, Google Maps (Places API) is used as a backup. Fares use straight-line distance. Encryption of stored data and the family web page are not built yet.

Uses Saaras to listen (falling back to the registered language if it detects another), Sarvam 105B to understand, Mayura to translate and Bulbul to speak.

## Run

    pip3 install sarvamai
    echo "SARVAM_API_KEY=your-key" > .env
    python3 voice.py          # open http://localhost:8000, create a profile, talk
    python3 cab.py --register amma te-IN "Ameerpet, Hyderabad"   # or create one here
    python3 cab.py --user amma            # type as the parent; "cut" drops the call
    python3 cab.py --user amma --family   # bookings, messages, learned nicknames
    python3 -m unittest test_cab

## Profiles (demo sign-in only)

Each profile has an ID, a password, a default language and a home address, and its
own memory file (places, trips, nicknames). Passwords are stored hashed, but this is
not real authentication: it runs only on this machine, so do not reuse a real password.
