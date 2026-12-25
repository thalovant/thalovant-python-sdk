# Porting: a send that returns means the hub holds the session

Caveats first:

- This costs up to 750 ms on the first send over a WebSocket link just opened
  with XX, when the hub stays silent. Nothing else is slower.
- It proves the hub kept the connection, not that it acted on the message. A
  hub can take an event and drop or deny it without a word.
- A refusal that arrives later than 750 ms after the handshake is not seen.
- A transport with no close to read (MQTT, a caller's own transport) can tell
  nothing more than before.

## What went wrong

A person ran `thalovant emit` with an identity file copied without its key
folder. The SDK made a new Noise key and opened the link with XX. The hub had
another key pinned for that client, logged `client Noise static key
contradicts the pinned key`, and closed the connection. The command printed
`sent` and exited 0. The event never reached the hub's bus.

The cause is in the handshake, so every SDK that speaks protocol v3 should
check itself:

1. In `XXpsk2` the client's static key travels in the **last** handshake
   message. The client writes it, has its transport keys, and is ready to
   send. Nothing comes back: a hub that accepts says nothing, and a hub that
   refuses closes (1008, or with no status).
2. So "handshake complete" on the client after XX means "I wrote my last
   message", not "the hub accepted me".
3. A fire-and-forget send writes one frame and waits for no answer. If it
   returns as soon as the frame is written, the hub's close arrives after the
   call has returned, and nothing reads it. On loopback the close usually
   arrives first and the write fails, which hides the hole in tests. On a real
   network it loses the race.

`KKpsk0` does not have this hole. The hub can only write its handshake answer
with the client's pinned key and the shared secret, so reading that answer is
the hub's acceptance.

A question (`ask`) does not have it either: it waits for an answer, so a
closed link ends it with an error.

## The rule

A fire-and-forget send (`emit`, `send_utterance`, `reply`, `send_action`,
`send_code`, `propagate`, `escalate`, `broadcast`, and any tool or command
that reports success for one) returns normally only when both are true:

- the frame was written to a live link, and
- the hub is known to hold the session.

The hub is known to hold the session when one of these has happened on the
current connection:

| Signal | Why it proves acceptance |
| :--- | :--- |
| The handshake was KK | the hub answered with the pinned key |
| A frame from the hub decrypted under the session's keys | only an accepted session has them on the hub side |
| The link is still open `REFUSAL_SETTLE_MS` (750 ms) after the handshake | the link-keeping contract: a refusal comes inside that window |
| The carrier answers each request (HTTPS polling) | the send itself was answered, or failed |

Write the frame first, then wait for whichever comes first: one of the signals
above, or the link closing. Do not delay the frame, and do not sleep for a
fixed time: the wait ends on the signal. On a link that already has a signal
there is no wait at all.

Do not write the frame a second time when the link closes during the wait.
The hub may have taken the first one.

Traps found in review of the Python change:

- If the send redials after a failed connect and cleans up through the same
  `close()` a caller uses, do not take that cleanup for the caller hanging up.
  Python counted closes from before the dial and then swallowed the refusal
  of the second link.
- A wait that runs out of time is not acceptance; only the signals are. During
  a teardown the window's timer is already cancelled, and time passing proves
  nothing. Check the signal for the link the call waited on, not for whichever
  link is current.
- "Still up when the window ends" is only true once the reader has had its
  turn. If the program held the event loop (or the reading thread was starved)
  around the window's end, the timer and a close that arrived in time are
  handled together, and a timer that looks at a "connected" flag only the
  reader clears accepts a refused link. A second timer a few milliseconds
  later has the same hole when the loop is held between the two. Order the
  decision after the reader instead of after a time: Python lets the loop turn
  eight times after the timer (the socket hands a close to the reader in one
  to three) and accepts only if the socket and the reader still say open. A
  runtime that reads on its own thread can ask the reader to confirm, or check
  "close received" on the socket.
- Keep the verdict with the session it ended, one object per session, not in a
  flag or a single slot on the transport. A redial or a disconnect that starts
  as the close arrives moves the transport on, and a waiter that then reads
  the current state gets a generic error, a later session's verdict, or
  nothing.
- The send takes hold of its session's verdict before the write and asks that
  one afterwards. The write can finish, the hub's refusal be read and the
  caller close the client, all before the send looks: asked about "the current
  session" it finds none, and the caller's close then made it return as sent.
  For the same reason, never give a later failure (a dial that did not start)
  the refusal of an earlier session.
- A caller closing the client ends the wait quietly only when the hub has said
  nothing. A refusal already received is still raised. Wake the waiters when
  the teardown starts, not when its cleanup is done.
- A socket library may hold a close before it hands it to your reader.
  aiohttp answers a close frame with no status and then waits for the hub to
  end the connection, a round trip later: the socket says closed, the reader
  has nothing yet. Do not accept in that gap, and do not give up on the
  verdict in it either: wait for the reader, with an upper limit so that no
  wait is unbounded.
- Record with the session whether its handshake was XX. The next dial resets
  the handshake state, and a refusal read after that must still be the
  client-key-rejected error.
- A write that fails must not settle the session's verdict as "ended, no
  reason" while the reader is still running: the reader may hold the hub's
  close. Let the reader end the session.
- Only the caller's own close counts as the caller closing. Python's redial
  cleanup goes through the same `close()`, also when it belongs to another
  send running at the same time; it is counted apart.

## What to raise

Classify the close exactly as the link-keeping contract already does
(`contracts/conformance/link-keeping-vectors.json`): a close with code 1000,
1005 or 1008, during the handshake or within `REFUSAL_SETTLE_MS` after it,
before any authenticated hub frame, is a refusal. A code the transport learns
more than `CLOSE_CODE_GRACE_MS` (250 ms) after the close does not count: that
close is a drop.

| The link closed | Raise |
| :--- | :--- |
| as a refusal, after an XX handshake | the client-key-rejected error, with the key folder in use and the other candidate folder (Python: `ThalovantClientKeyRejectedError`) |
| as a refusal, otherwise | the hub-refused error (Python: `ThalovantHubRefusedError`) |
| any other way before a signal (1006, 1011, a reset) | the connection error (Python: `ThalovantConnectionError`) |
| because the caller closed the client during the wait | nothing: the frame was written, the caller ended it |

Two older paths gave an untyped error for the same refusal, and belong to the
same fix:

- The close wins the race and the write fails ("not connected"). Look at why
  the link stopped before raising the generic error.
- `connect()` saw the refusal and the send wrapped it in a generic "failed
  before publication" error. Raise the refusal itself.

A command or tool that prints success prints it only after the send returned.
On failure it exits non-zero (or returns a tool error) and its machine-readable
output says so: Python's CLI prints `{"sent": false, "error": "<class>",
"message": "..."}` with `--json`.

## Health checks and diagnostics

The same hole is in anything that calls a link healthy because the handshake
finished: a `healthcheck`, a `doctor`, a tool that prints "connected". Python's
`thalovant doctor` printed `connect: ok` on a refused link, and `thalovant
health` printed `ok` whenever the close had not arrived yet.

- Wait for the same signals after connecting, before reporting.
- A refusal is the result, with the refusal's message as the reason. Python's
  `healthcheck()` raises the refusal error, because programs poll it in a loop
  and a refused link is not a state to poll again; any other drop stays a
  not-ok snapshot. `doctor()` fails its connect check with the refusal as the
  detail.
- A link that looks up while the verdict could not be had (the wait failed,
  or a redial put a new session under the check) is not healthy either.
  Python reports it as connected, not ok, with "not confirmed" as the error.
  Take the snapshot first and read the verdict after.
- A command that prints the result exits non-zero. Python's `--json health`
  names the refusal's class in an `error` member. `--json doctor` does not: its
  report has only `name`, `ok`, `detail` and `duration_ms` per check, so the
  refusal is the failed check's `detail` text. Give a diagnostic report a
  class member if your SDK's report type has room for one.
- A diagnostic command should open the connection itself. If the program
  connects before the command runs, a refusal seen during connect ends the
  program before the report is printed.

## Where to put the wait

Python waits in the send, after the write (`AsyncThalovantClient._publish` in
`src/thalovant/client.py`, `AsyncHiveMindTransport.settle`, `.verdict` and
`_Verdict` in `src/thalovant/_hive.py`). `connect()`, `ask()` and reconnection
keep their timing.

Waiting in `connect()` instead is also correct, and simpler: every caller then
gets an accepted link. It makes every connect over XX 750 ms slower, questions
included, so skip the wait there for KK and for a carrier that answers each
request.

## How to test it

A fake hub that closes at once is not enough: the close arrives before the
client writes, the write fails, and the test passes on unfixed code for the
wrong reason. The fake must refuse the way a real network shows it:

1. Complete the XX handshake as the responder.
2. Read the client's next frames (the HELLO and the event) **without
   answering**.
3. Then close, with 1008 and with no status (two cases).

For a health check the client sends nothing after the HELLO, so give the fake
a delay instead: read the HELLO, wait 200 ms, close.

Python's fake is `FakeHub.key_refusal_code` and `key_refusal_reads` in
`tests/fake_hub.py`. The tests are `tests/test_sent_means_the_hub_has_it.py`.
The ones to carry over:

- every fire-and-forget send on a refused link raises the client-key-rejected
  error (hub reads two frames, then closes; with 1008 and with no status);
- the same when the hub closes before the write;
- a non-refusal close in the window raises the connection error, not a
  refusal;
- the first send on a silent XX link returns after the window, and the hub has
  the frame;
- a paired (KK) link and a link the hub has already spoken on do not wait;
- closing the client during the wait ends it without an error;
- a first dial that fails, then a second link the hub refuses, still raises
  the refusal;
- a teardown during the wait ends it at once with the connection error, even
  when the cleanup is slow;
- the program holds the event loop (or starves the reader) past the window, or
  just as it ends, while the hub's close is on the socket: the refusal, not a
  return;
- the refusal is read and the caller closes the client after the write and
  before the send looks: still the refusal;
- two refused sessions in a row: a waiter on the first still gets the first
  one's refusal;
- another send's cleanup before a redial does not end the wait as a caller's
  close would;
- the health check and the diagnostics on a refused link (hub closes 200 ms
  after reading the HELLO, and as the handshake ends): not ok, the refusal as
  the reason; on an accepted link their output is unchanged;
- a command or tool that reports success reports failure instead, in text and
  in its machine-readable form, and prints one result, not two, when closing
  fails after a confirmed send.
