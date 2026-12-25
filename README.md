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
    python3 cab.py --register te-IN "Ameerpet, Hyderabad"   # once: language and home
    python3 cab.py            # type as the parent; "cut" drops the call
    python3 voice.py          # talk instead: open http://localhost:8000
    python3 cab.py --family   # bookings, messages, learned nicknames
    python3 -m unittest test_cab
