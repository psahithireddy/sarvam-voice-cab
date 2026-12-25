# Connecting a real phone number (Sarvam voice agent)

    Parent's phone -> Sarvam number -> Sarvam voice agent -> phone_api.py -> family app data

Not yet tried on a real call. Field names in Sarvam's dashboard may differ slightly.

## 1. Number

Deploy -> Phone Numbers -> Add Connection -> Rent from Sarvam (needs KYC). Buy one number.

## 2. Run the server and give it a public address

    python3 phone_api.py                              # port 8002, creates AGENT_TOKEN in .env
    cloudflared tunnel --url http://localhost:8002    # prints a public https address

Only the phone actions are exposed, and each needs the token. The web app on port 8000 stays local.
The quick tunnel's address changes on every restart, and this computer has to stay on.

## 3. Tools

Each is an API tool: method POST, URL `<public address>/<name>`, auth type bearer with the value of
`AGENT_TOKEN` from `.env`. Every body also has `"caller": @User Identifier` and
`"call_id": @Interaction ID`.

| Tool | When | Other body fields |
|---|---|---|
| `start` | on start | none |
| `find_place` | during call | `query` (English map search), `words` (their exact words), `slot` (`drop` or `pickup`), `name` (only if they said a proper name) |
| `set_trip` | during call | `drop_id`, `pickup_id` (or `home`), `riders`, `vehicle` (`auto`, `car`, `large car`) |
| `read_back` | during call | none |
| `book` | during call | `heard` (their answer, exactly) |
| `cancel` | during call | `heard` (empty the first time, then their answer) |
| `tell_family` | during call | `message` |

## 4. Agent instructions

    You are on a phone call helping an elderly person book a cab.
    First call the start tool. If "known" is false, say the "say" text and end the call.
    Speak the returned language, in short simple sentences, one question at a time.
    When a tool returns "say", say it faithfully in their language. Follow "next".

    Understand what they tell you before booking. Knee or bone pain -> search "orthopaedic hospital",
    tooth -> "dental clinic", eyes -> "eye hospital", medicines -> "pharmacy". You are not a doctor.
    For chest pain, trouble breathing, a bad fall, fainting or heavy bleeding, first tell them to call 108.

    Use find_place for every new place, and set_trip each time they agree to something.
    Never invent a place, fare or time. Never swap a place they named for a similar one.
    Collect destination, number of people, pickup (ask "Should we pick you up from your home?")
    and vehicle. Then call read_back, say it exactly, and call book with their answer.
    Only say a ride is booked when book returns "booked": true.

## Limits

- The server checks the answer passed in `heard` before booking, but the agent supplies that text.
- Rides are mock. No cab is booked.
