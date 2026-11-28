# Porting: a lasting hub session id

Python 0.14.0 only, so far. The other SDKs take a new session id for every
connection, so a reply a hub sends later (a reminder, a timer's follow-up) is
lost once they reconnect.

## What the hub does (hivemind-core 5.3.10a1, WebSocket)

- It files a connection under `name::session_id`; the session id is the one in
  the client's HELLO.
- A later reply is delivered only to a connection filed under exactly that name.
- A second connection that declares a name in use is given a suffix of the hub's
  own, which it keeps while it lasts. The client is not told.
- It notices a dead link after its ping interval plus timeout (30 s + 20 s).

Over HTTPS polling and MQTT the hub keys connections by access key, so no suffix
arises.

## What to build

1. An optional session id, validated as 1 to 128 of `A-Za-z0-9._-` and not
   `default`, used in every HELLO and as the default session of outgoing
   messages.
2. When it is given, for WebSocket links only:
   - Note, per hub and id, when a link ends without a close frame from the hub:
     a read error, a failed send, the client's own close.
   - A connection opened within 65 s of that is replaced once, no sooner than
     65 s after it.
   - Replace it only when idle: nothing sent or received for 10 s, and no call
     waiting for an answer or an event.
   - Never replace one that has carried an utterance (also wrapped for the
     mesh): later answers are addressed to its name.
   - Close it while still reading, so the hub's close frame is seen; if none
     comes, note the end as above. Then dial at once, without the backoff.

The reference tests are `tests/test_hub_session_id.py`.
