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

An optional session id, validated as 1 to 128 of `A-Za-z0-9._-` and not
`default`, used in every HELLO and as the default session of outgoing messages.
The application makes it once and saves it. The user agent is part of the name
as well: an application that uses the id sets a user agent without a version in
it, and the documentation says so.

Do not add a second reconnect to take back a suffixed name. Python tried it and
two reviews showed it could drop replies that would otherwise arrive: a client
cannot know what is still owed to the connection it has. The suffix case needs
the hub to hand a name to the newest connection of the same client.

The reference tests are `tests/test_hub_session_id.py`.
