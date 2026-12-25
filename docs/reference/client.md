# Client

::: thalovant.client.ThalovantClient

::: thalovant.client.AsyncThalovantClient


Connection deadlines include authenticated readiness as of 0.5.8. A timeout
raises `ThalovantConnectionError`; the additional best-effort readiness allowance
from 0.5.7 is removed. Timed-out and cancelled attempts retain cleanup ownership,
so a later connect waits for that work within its own deadline. Explicit close
uses a caller deadline; `wait_closed()` observes retained cleanup after timeout.

As of 0.5.11, failed HTTP cleanup retains the original session and affinity cookie.
`ask()` waits for a link that was up and dropped: up to six seconds, never past
its `timeout`, then it sends the question. A question that may have reached the
hub is never sent again. An explicit `timeout` covers the whole call, waiting in
line included; a question whose time runs out in line is not sent, and the
connection stays open. See `thalovant._question`.

`emit()`, `reply()`, `send_utterance()`, `send_action()`, `send_code()`,
`propagate()`, `escalate()` and `broadcast()` wait for no answer. Returning does
not mean the hub acted on the message, and over MQTT or a `transport=` of your
own it does not mean the hub accepted the connection either: no close can be
read there. On a WebSocket and over HTTPS polling it means the message was
written and the hub holds the session. A hub that refused the session raises
`ThalovantClientKeyRejectedError` or `ThalovantHubRefusedError`; a link that
closed otherwise before the hub confirmed it raises `ThalovantConnectionError`.
The message is not written again. If you close the client while one of these
calls waits, it returns at once without an error, and without the hub having
confirmed anything. The first send on a WebSocket link opened
with a new key (an XX handshake) returns up to 750 ms after the handshake,
unless the hub has sent something first; the message goes out at once. See
`AsyncThalovantClient.emit` and `AsyncHiveMindTransport.settle`.

`close()` and `wait_closed()` report the failure, and reconnect is blocked until
an explicit `close()` retry on the same client obtains a positive disconnect
acknowledgment. From 0.5.12, the upstream `/disconnect` reply
`{"error": "Already Disconnected"}` also acknowledges cleanup after a lost
successful response. Other errors still retain the admission.
Automatic retirement preserves a primary connection error without
silently retrying a failed admission. If a direct transport call already owns
cleanup, another explicit close reports that cleanup is in progress.

For `connect()` and `close()`, only `timeout=None` selects the configured default.
Zero, negative, infinite and NaN timeouts expire immediately before transport I/O
or a lifecycle change. Pass a positive finite budget to initiate cleanup.
