# Voice cab booking for parents (Sarvam Year-End Hackathon)

A parent says where to go in their own words ("monna poina doctor"), and the app
works out the place from past trips, nicknames and landmarks.

**Status:** typed prototype. Rides, drivers, places and fares are all mock. Voice,
encryption of stored data and the family web page are not built yet.

Uses Sarvam 105B to understand the request and Mayura to translate replies.

## Run

    pip3 install sarvamai
    echo "SARVAM_API_KEY=your-key" > .env
    python3 cab.py --register te-IN   # once, when the parent is signed up
    python3 cab.py            # type as the parent; "cut" drops the call
    python3 cab.py --family   # bookings, messages, learned nicknames
    python3 -m unittest test_cab
