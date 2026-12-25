# Connecting a real phone number (Sarvam voice agent)

    Parent's phone -> Sarvam number -> Sarvam voice agent -> phone_api.py -> harness + family data

There are two agents on a call. Sarvam's only relays: it passes on what was heard and speaks the
reply. Ours (`agent.py`) decides everything. Field names in Sarvam's dashboard may change.

## 1. Number

Deploy -> Phone Numbers -> Add Connection -> Rent from Sarvam (needs KYC). Buy one number.

## 2. Run the server and give it a public address

    python3 phone_api.py                              # port 8002, creates AGENT_TOKEN in .env
    cloudflared tunnel --url http://localhost:8002    # prints a public https address

Only the phone actions are exposed, and each needs the token. The web app on port 8000 stays local.
The quick tunnel's address changes on every restart, and this computer has to stay on.

## 3. Tool

One API tool: name `hear`, run "During the conversation", method POST, URL `<public address>/hear`,
auth type bearer with the value of `AGENT_TOKEN` from `.env`.

| Body field | Value |
|---|---|
| `caller` | @User Identifier |
| `call_id` | @Interaction ID |
| `said` | the agent fills it: the caller's latest words, exactly |

Response template: `{{say}}`. **Without a template the agent never sees the reply** and makes things
up. Under Advanced, set Max wait to 30 seconds.

## 4. Agent instructions

Greeting: `Namaste! This is your cab helper.`

    You are the voice of a cab helper on a phone call with an elderly person.
    You do not decide anything yourself. Every time the caller speaks, including the first time,
    call the hear tool with "said" set to their words, copied exactly, in their language.
    Then speak the reply from the tool, faithfully and completely. Add nothing of your own.
    Never name a place, fare, driver or time that is not in the latest reply, and never say a ride
    is booked or cancelled unless the reply says so.
    If the tool fails, say sorry, you could not hear properly, and ask them to say it again.

## 5. Put it on the number

1. In the agent, open the version menu and **Commit agent**.
2. Deploy -> Inbound calls -> Create inbound: pick the agent, the committed version and the number.

To publish a later version: **Actions -> Pause**, **Actions -> Edit**, pick the version,
**Update deployment**, then **Actions -> Resume**. The number does not answer while paused.

## Status on 26 Dec 2026

- A Hindi booking through `phone_api.py` with real Sarvam calls worked on a copy of the data, with
  replies in 1-2 seconds. This did not go through the phone.
- The first two real calls were short and neither reached a booking.
  - First (seven separate tools, no response templates): the agent never saw our replies and made up
    a hospital.
  - Second (`hear`): the server got five requests two seconds apart for what the transcript showed
    as one turn. The reply was muddled and the call ended.
- Later calls that night, with the 4-second resend check in place, completed two bookings.
  They showed two problems:
  - Sarvam sent one sentence in growing pieces. The server now waits 1.5 seconds and acts only on
    the longest. Pieces further apart still count as separate turns.
  - Asking for the cheapest option at the read-back booked the car already quoted. Code now picks
    the cheapest vehicle that fits and reads the trip back before booking.
- **Neither of those two fixes has been tried on a call.**

## Things that cost time

- An empty response template means the agent only gets "Request completed successfully".
- A tool set to "When the call starts" runs without the model.
- Sarvam will not delete a tool the agent still refers to. An old `start` tool is left, switched off
  with **Include in context**.

## Other routes considered

- Move the conversation into Sarvam's agent and keep only facts and booking checks here.
- Rent a number directly from a telephony provider and stream the audio to our own server, leaving
  one agent. This needs new audio code and has not been built.

## Limits

- The server decides from the words in `said`, but the agent supplies that text and speaks the reply,
  so it could still misquote either one.
- Rides are mock. No cab is booked.
