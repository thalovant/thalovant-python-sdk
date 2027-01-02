# Changelog

## Unreleased

- **A redirect is refused on a session you pass in as well.** 0.14.12 refuses a redirect of the WebSocket request on the session the SDK makes. An `aiohttp.ClientSession` of yours still followed it, with the access key in the URL. The SDK now asks for no redirect on that request too, and does not change your session.
  - Read first: a hub address that redirects stops connecting on your session as well. Use the hub's own address.
  - The refusal goes through `ClientSession._ws_connect`, a routine aiohttp does not document, because `ws_connect` takes no such option. Checked on aiohttp 3.11.0 and 3.14.5. With an aiohttp that has no such routine the connection fails before anything is sent, and the error says why.
  - An object that is not an `aiohttp.ClientSession` is used through its own `ws_connect`, as before. A subclass of `ClientSession` that overrides `ws_connect` is no longer called through its override.
  - An answer from 300 to 399 to the WebSocket request now reads "answered with a redirect" on either session. 300 and 304 to 306 read "refused the WebSocket upgrade" before.
  - The trace that `docs/cleartext-and-tls.md` gave for your session is no longer needed.
  - HTTPS polling and the API clients already asked for no redirect on every request. Nothing changes there; they are now tested with a session of the caller's.
  - Tests: `tests/test_redirects_on_a_callers_session.py`.
- **A `ws://` hub that is not on this computer is refused.** The access key is in the WebSocket URL, so `ws://` showed it to anyone on the path. `connect()`, `ask()` and the sends raise `ThalovantCleartextRefusedError` (new, a `ThalovantConnectionError` with a `host`), which says what to do, before anything is dialled.
  - Read first: this stops a client that reaches its hub over `ws://` on a home or office network. Use `wss://`, or pass `allow_cleartext=True` (`--allow-cleartext`) if you trust the network. `localhost`, `127.0.0.0/8` and `::1` still work.
  - `AsyncHubSession.run()` raises it at once instead of retrying. `HubSession` stops connecting in the background and logs the reason once. `doctor()` and `thalovant health` name it. Every other failure is retried as before.
  - HTTPS polling and MQTT already refused to run without TLS. Nothing changes there.
- **New: `ca_file`**, a PEM bundle to check the hub's certificate against, for a hub with its own CA. On the clients, the three transports and the command line (`--ca-file`). Use it in place of `self_signed=True`, which checks nothing.
  - An empty or blank `ca_file` raises `ValueError`. It is never read as "use the public authorities".
  - The SDK does not load the default certificates for a link with `ca_file` or `self_signed=True`, so a broken `REQUESTS_CA_BUNDLE` does not stop it.
- **A redirect of the WebSocket request is no longer followed.** It could lead off TLS with the access key in the URL. The connection fails with a `ThalovantConnectionError` that says so, and is retried like any other. Read first: a hub address that redirects stops working; use the hub's own address.
- **A `ws://` link to this computer never goes through a proxy** named by `HTTP_PROXY` or `ALL_PROXY`, with or without `NO_PROXY`. An API at `http://localhost` is reached directly too.
- **`self_signed=True` logs a warning** on `thalovant.transport`, once for each connection.
- The rule, for every SDK: `docs/cleartext-and-tls.md`. Tests: `tests/test_cleartext_and_tls.py`.
- **`AsyncHubSession.run()` connects again as soon as the computer wakes up or changes network.** The link is gone then, but nothing says so: it took about 30 seconds for the ping to go unanswered. It now looks every 2 seconds, and replaces the link at the first look that finds a move. How long the new link then takes depends on the hub and the network. A call under way is not cut; the link is replaced after it. With no link, a wait between attempts ends at once.
  - Read first: `run()` looks every 2 seconds at the addresses the computer goes out from. Nothing is sent. Another address, such as a renewed temporary IPv6 one or that of a VPN, replaces the link once.
  - A sleep or a change of network while it is connecting is seen as well.
  - An old link that does not finish closing holds up the new one for a quarter of a second at most. `close()` waits up to five seconds for it, then cancels it. A handler unsubscribed meanwhile hears nothing more from the old link.
  - `HubSession` is not changed: it has no loop of its own.
  - New: `LinkSupervisor.moved()`, for a program that keeps its own link with it. Tests: `tests/test_moves.py`. Porting brief: `docs/follow-the-computer-porting.md`.
- **A reply or an emit that fails no longer closes a live link that another call of the `AsyncHubSession` is using.**
- **`AsyncHubSession.on()` called while a new link settles** (0.75 seconds after its handshake) now reaches that link. The handler was kept, but heard nothing until the link after it.
- **A question has one deadline.** With an explicit `timeout`, `ask()` on `ThalovantClient`, `AsyncThalovantClient`, `HubSession` and `AsyncHubSession` counts everything against it: the wait behind another call on a `HubSession`, the wait behind another message on the connection, connecting, sending and collecting the reply. Before, a `HubSession` question that waited 5 s for another call still got its whole `timeout` afterwards, and one that stood behind a long message could be written after its `timeout`. The default (no `timeout`) keeps its 45 extra seconds when a managed hub confirms the question is queued.
- **A question has one recovery window.** The six seconds a question may wait for a dropped link were counted again when a session handed the question to its client, so it could go out ten seconds after it was asked. Closing the old link is inside the window as well.
- **A question that runs out of time while it stands in line no longer closes the connection.** The link was only busy, and other calls were using it. The question is withdrawn and never written.
- **`HubSession.ask()` and `AsyncHubSession.ask()` also send a question whose link closed before its first byte was written**, with a client made with `auto_reconnect=False`. It failed at once before. A question that may have reached the hub is still never sent again.
- After a question has waited its window in vain, the next one fails at once. A link that came up in the meantime no longer loses its good name to that older wait.
- **Redaction**: a control character before a URL (`"\0https:user:pw@host"`) no longer hides its `user:password@` from `as_dict()` and `repr()`. A URL in the `hub`, `client` or `selected_endpoint` part of `BootstrapIdentityResult.as_dict()` is now read the way an endpoint is, so `https:/user:pw@host`, `https:user:pw@host` and a URL that does not parse lose their credentials there too.
- **Redaction cuts the credentials and nothing else.** `"ht\ttps://user:pw@\nhost/a"` lost its tab and its newline too, a scheme in capitals was printed in small letters and an empty `?` or `#` was dropped. `mqtt:/alice@example.com` and `mqtt:///topic@name` have no user in them, only a path, and are now left alone. `http`, `https`, `ws`, `wss`, `ftp` and `file` URLs are cut whatever the number of slashes, as before.
- **`repr()` and `str()` of a `BootstrapIdentityResult` or a `SelectedHubEndpoint` no longer print `user:password@`** from a URL in `hub` or in the endpoint. `as_dict()` already took it out; `print(result)` did not. The values themselves are unchanged.
- An identity whose `default_port` or `defaultPort` is blank (`null`, `""` or spaces) takes the port under the next name that has one. It got 5679, or an error for spaces. A port that is no number still raises, and the message names the field that holds it.
- Known limits: closing a connection that died under a question already sent is not counted in its `timeout` (up to 8 s more on a `HubSession`), and when the time runs out while the question is already being written, the connection is closed as before, so the rest of a long question may not go out.
- The headings below now carry their version and release date; those since 0.11.0 did not.
- Tests: `tests/test_question_deadlines.py`. Porting brief for the other SDKs: `docs/question-deadlines-porting.md`.

## 0.14.9 — 2026-12-25

- **`thalovant emit` and `thalovant utter` no longer print `sent` when the hub refused the connection.** Seen on a real hub: an identity file had been copied without the `hivemind` key folder beside it, so the SDK made a new Noise key; the hub had pinned another one, logged `client Noise static key contradicts the pinned key` and closed the link. The command printed `sent` and exited 0, and the event never reached the hub's bus. Cause: after an XX handshake `connect()` returns when this side has written its last message, before the hub has judged it. The event was written, the call returned, and the hub's close arrived after nobody was looking.
  - `emit`, `reply`, `send_utterance`, `send_action`, `send_code`, `propagate`, `escalate` and `broadcast`, on `ThalovantClient` and `AsyncThalovantClient`, now raise what the hub said: `ThalovantClientKeyRejectedError` (it names the key folders and what to do), `ThalovantHubRefusedError` for any other refusal, and `ThalovantConnectionError` when the link closed some other way before the hub had confirmed the session. The message is not written a second time.
  - Returning from one of them now means the message was written and the hub holds the session. It still does not mean the hub acted on it: a hub can take an event and drop or deny it, and a refusal that arrives later than 750 ms after the handshake is not seen. Over MQTT, and with a `transport=` of your own, there is no close to read, so nothing more is known there than before. A call the caller cuts short with `close()` returns at once, without the hub's confirmation, unless the hub's refusal had already arrived: that is still raised.
  - Cost: none on a link opened with KK (every connection after the first with a key), on a link older than 750 ms, on one the hub has already sent something on, or over HTTPS polling. On a WebSocket link just opened with XX (first contact, or a key the hub has not pinned) the first of these calls returns 750 ms after the handshake unless the hub sends something first. That is the wait on a silent hub, not a ceiling: a refusal sent as a close frame with no status is handed over by the socket only when the hub ends the connection, and the call waits for it (10.75 s at the very most, then a connection error). The message itself goes out at once. Measured against the in-process hub, median of 15: `emit` on first contact 0.1 ms before and 751 ms now; on a paired link 0.1 ms before and now; on an established link 0.1 ms before and now.
  - A refusal that `connect()` had already noticed reached these calls as `ThalovantConnectionError("HiveMind transport failed before publication.")`, with the reason only in `__cause__` (always over HTTPS polling), or as "transport is not connected" when the close won the race against the write. Both are now the typed error. A changed hub key (`ThalovantHubKeyChangedError`) is raised as itself too.
  - CLI: a refused `emit` or `utter` prints the error on stderr and exits 1. **`--json emit` and `--json utter` now print JSON**: `{"sent": true}`, or `{"error": "<error class>", "message": "...", "sent": false}` on any failure. They printed the bare word `sent`.
  - **`thalovant doctor` and `thalovant health` no longer say `ok` on a link the hub refused.** Same cause: `doctor` printed `connect: ok - connected and handshake completed` and exited 0, and `health` printed `ok` whenever the hub's close had not arrived yet. `healthcheck()` now waits for the hub's verdict and raises `ThalovantClientKeyRejectedError` or `ThalovantHubRefusedError`; a link that dropped any other way is still returned as a snapshot with `ok` false, and so is a link that looks up while the hub's verdict on it could not be had (`last_error` says it is not confirmed). `doctor()` fails its `connect` check with the refusal as the detail. `thalovant health` prints `failed` and the refusal as `last_error`, exit 1, and `--json health` adds `"error": "<refusal class>"`. Both commands now open the connection themselves, so `thalovant doctor` against a hub that is away prints its report with a failed `connect` check instead of one error line. Cost: the same 750 ms, the first time a key is used against a hub over a WebSocket; nothing on later runs. `ThalovantAgent.run_forever()` polls `healthcheck()`, so it now stops on a refused link at the first poll instead of redialling until a dial happens to see the close.
  - Not changed: `ask()`, `listen()`, `intents()`, `connect()` and reconnection. `connect()` on a WebSocket still returns before the hub's verdict, and `ask()` on a refused link fails with a generic connection error; see `SUGGESTIONS.md`.
  - Tests: `tests/test_sent_means_the_hub_has_it.py`. Porting brief for the other SDKs: `docs/sent-means-accepted-porting.md`.


## 0.14.8 — 2026-12-24

- By default, `ask()` waits 12 seconds. If a managed hub confirms it queued this question during recovery, the client allows up to 45 extra seconds once, without resending. A silent hub gets no extra time. Set `timeout` for a fixed deadline.


## 0.14.6 and 0.14.7 — 2026-12-17

- **A redial that hangs no longer blocks `HubSession` or `AsyncHubSession`.** The session held its lock for as long as a connection attempt took, so a hub that accepted the connection and then said nothing held up every later question, past its own `timeout`, and `close()`. An attempt now runs on its own: a question waits for it no longer than it has, `close()` does not wait for it, and there is still one attempt at a time.
- **A question asked while the hub link is down is no longer lost.** `ask()` on `ThalovantClient`, `AsyncThalovantClient`, `HubSession` and `AsyncHubSession` waits for a link that was up and dropped, for up to six seconds and never past its `timeout`, then sends the question. The same when the link goes after it was found ready and before the first byte of the question is written. A question that may have reached the hub is never sent again, so a light is not switched twice. A hub that was never reached is not waited for, and after a wait of the whole six seconds has run out the next question fails at once until a link is up again.

## 0.14.4 and 0.14.5 — 2026-12-15

- **`ThalovantIdentity.from_mapping` reads `defaultPort`** as a spelling of `default_port`, as the Node, .NET, Kotlin, Swift and embedded-C SDKs do. The default port stays 5679; the Rust SDK now agrees. Reported by Akrem Ziani (@akremziani).
- **`_redact_credentials` strips userinfo from `https:user:pw@host`** (a special scheme: `http`, `https`, `ws`, `wss`, `ftp`, `file`, with no slash after the colon), which URL readers take as `https://user:pw@host`. It stayed in `as_dict()` and in `repr()` of an identity. Found by CodeRabbit on thalovant-rust-sdk#109. Other schemes still need a slash or backslash (`mqtt:zoé@example.com` is left alone).

## 0.14.3 — 2026-12-15

- **`repr()` of a `ThalovantIdentity` no longer prints `user:password@` from `default_master`.** The field was printed as written, so `print(identity)` or `log.debug("%r", identity)` leaked a password embedded in the hub URL, although the class docstring said `repr()` hides secrets. `repr()` now shows the redacted URL (as `as_dict()` already did) and still leaves out `access_key`, `password` and `metadata`. Reported privately by Akrem Ziani ([@akremziani](https://github.com/akremziani)).
- **`_redact_credentials` also strips userinfo from `https:/user:pw@host` and `https:\\user:pw@host`**, which `urlsplit` reads as having no authority but clients read as `https://`. Found in the same report.

## 0.14.2 — 2026-12-15

- **`as_dict()` keeps a redacted URL's host as written**: `_redact_credentials` cuts only `user:password@`, so an IPv6 host keeps its brackets, a malformed port no longer raises, and `user:password@:8443` loses its password too. Query strings are not redacted (the README no longer calls the output safe to log without saying so). Found by CodeRabbit on PR 124.
- **`BootstrapIdentityResult.as_dict()` takes `user:password@` out of two more places**: the identity's `default_master` (`ThalovantIdentity.as_dict()` without secrets), and a scheme-less `//user:password@host` reference in `hub`, `client` or `selected_endpoint`. `as_dict(include_secrets=True)` is unchanged. Found by CodeRabbit on PR 122.
- **An intercom error keeps no `input` or `ctx` member.** On every intercom route, every `input` and `ctx` member of the API's error body is dropped, at any depth, before the error, its message and `problem` are made: those are where a validation error repeats the request. The API already leaves them out of an intercom 422 (`app/middleware/errors.py`); this keeps them out if its handler regresses (security review L5). Text the API put in `detail` or `message` is not matched and stays. Other routes still keep the whole body in `problem`.
- **An API out of reach no longer keeps the transport's exception.** `ThalovantAPIUnreachableError` was raised `from None` inside the handler, which hides the original from a traceback but keeps it as `__context__`; a requests error carries the request on `.request`, its body (an announcement's text) included. The error now has no cause and no context, as a browser sign-in's already had.
- **`ThalovantAPIError.detail` reads `message`** when the body has no `detail` sentence, at the top and then inside a `detail` object. The intercom refusals (`urgent_scope_required`, `intercom_urgent_busy`, ...) carry their sentence there, so `detail` was `None` for them. A `detail` sentence still wins.
- **`ApiToken.ai_disclosure`**: the AI disclosure the API sends with a device-login token, to show at first contact (`None` from an API without it; `as_dict()` names it only when it is set).
- The shared `contracts/conformance/api-error-vectors.json` gains `fields` in every case's expectation and eight cases (a sentence in `message`, at the top and inside `detail`; `detail` winning over `message`; a blank `message`; `fields` at the top, inside `detail`, an empty top list that wins, and `fields` that are not a list).
- **`BootstrapIdentityResult.as_dict()`** (without `include_secrets`) strips `user:password@` from every URL in `hub`, `client` and `selected_endpoint`, as the other six SDKs already did.
- **`NativeSignIn.code_from`** compares the callback's port with the redirect URI's (a default port written out or left out is the same), as the Node SDK does: a callback that reached another port is not an answer to this attempt.
- The parity reference moves to `98ab2609ccfd` (`src/thalovant/control.py`, `errors.py`, `native_auth.py` and the api-error vectors): every SDK records `fields` and reads `message`; the intercom scrub, the port check and the URL stripping are behaviour each port should match (`docs/0.14.2-porting.md`).

## 0.14.1 — 2026-11-29

- `ThalovantNoReplyError` (a `ThalovantTimeoutError`, so existing handlers keep working): an ask the hub finished without speaking, which is how "stop" ends. The message is unchanged.
- `HubSession` and `AsyncHubSession` keep their link on it. Before, every such ask closed the hub connection and built another, and whatever the hub sent in between was lost.
- A deadline that passes before the hub says it finished now raises a plain timeout, "Hub did not finish the query within Ns.". It used to read "finished the query but did not emit a speak reply", which was not true of a hub that never answered.
- New shared cases: `contracts/conformance/no-reply-vectors.json` (`docs/no-reply-porting.md`).

## 0.14.0 — 2026-11-28

- A reminder, or anything else a hub sends later, can reach a client again after it reconnects, when the client keeps a lasting hub session id. The hub addresses a connection by name, and the name held a session id that was new on every WebSocket or HTTPS connection. `ThalovantClient(..., hub_session_id=...)` and `AsyncThalovantClient` (transports: `session_id=`) keep the caller's id for every connection; without it nothing changes. Set a fixed `useragent` as well: it is part of the name, and the default one carries the SDK version. What falls due while the device is away is still dropped, and a client back within about a minute of a link that died silently is still renamed by the hub until its next connection. Give an id to one running client only, and keep it like the identity file.
- Not yet in the other SDKs (`docs/lasting-session-id-porting.md`).

## 0.13.1 — 2026-11-15

Documentation-only patch. The published 0.13.0 files carry `Last Edit:` headers that main has since lost, and the connector docs name `music_assistant` as the only connector id while the API now activates `jellyfin` too (`thalovant-api` `policies/connectors.json`). Both are corrected; no behaviour changes. Validated from PyPI: `repr()` and `str()` of a create result and its identity print no secret (corrected on 2026-12-25: a `user:password@` in a hub or endpoint URL was still printed; see the top entry). Upgrading is optional for Python; `as_dict(include_secrets=False)` is unchanged (see `AUDIT.md`).

## 0.13.0 — 2026-11-14

- Home bridges and the connector gateway API (thalovant-api #521). `CONNECTION_TYPE_CONNECTOR` (`"connector"`) is the second link kind next to `CONNECTION_TYPE_HOME_ASSISTANT`: `create_client_identity(hub, name=..., connection_type="connector", spec={"connectors": ["music_assistant"]})` makes a home bridge. Everything below is additive and holds against an API that does not have it yet.
  - The platform now issues a connection's credentials (an `apiKey` or `password` in a spec is ignored), and the identity returned is the one in the answer. A create answered from an earlier request with the same `idempotency_key` (header `Idempotent-Replayed: true`, or a `replay` marker) carries none: it raises `ThalovantCredentialsNotReplayedError` (with `client` and `client_id`) instead of returning an identity the SDK made up. `BootstrapIdentityResult` gains `replayed`, `serves` (the account's own devices the link will serve on its hub, with a `count`) and `serves_warning` (set when there are none).
  - Typed errors, read at the top of the problem or inside an object `detail`, and `ConnectionProblemCode` for the codes: `ThalovantConnectionTypeUnavailableError` (422 `connection_type_unavailable`, `reason` `hub_operated_by_another_account`; a kind of `ThalovantUnsupportedConnectionTypeError`, so existing handlers keep working), `ThalovantConnectorsInvalidError` (422 `connectors_invalid`, `reason` `duplicate`, `own_kind` or `unknown_or_malformed`, `known`), `ThalovantOwnerOnlyBesideLinkError` (the three 403 `*_owner_only_beside_home_link` codes, `link_client_id`), `ThalovantHubScaleOutBreaksLinksError` (409, `links`), `ThalovantIdempotencyKeySpentError` (409) and `ThalovantPrivateHubOnlyError` (422 `skill_config_private_hub_only`, `settings`). `connection_type_unknown` and `connection_type_ambiguous` are `ThalovantUnsupportedConnectionTypeError` on any call. A refusal a typed mapping claimed (`connectors_invalid` whose detail names `connection_type`) is never re-typed as an unsupported kind.
  - The parity reference moves: a new `connector-connections` capability, required in Node, Go, Rust, Kotlin, Swift, .NET and MCP, not applicable in embedded-c (`docs/home-link-porting.md`). Home Assistant's integration needs `thalovant>=0.13.0` to read `serves` and the typed errors; 0.12.0 still works against the new API.

## 0.12.0 — 2026-11-12

- Intercom. A household hub can speak a short text aloud on its speakers, and the control plane covers the routes under `/v1/hubs/{hub_id}/intercom`: `announce(hub_id, text, targets, *, priority="normal", repeat=None, lang=None, idempotency_key=None, wait=False, wait_timeout=None, poll_interval=2.0)`, `get_announcement()`, `list_announcements(hub_id, *, limit=None, cursor=None)`, `list_intercom_speakers()`, `update_intercom_speaker()` (only what is passed is sent; `room=None` clears the room), `get_intercom_settings()` and `set_intercom_settings()`, on `ThalovantControlPlane` and `AsyncThalovantControlPlane`. Scopes: `intercom:read`, `intercom:send`, and `hubs:write` for settings and speakers. Intercom is announce-only and **not a certified safety system**; the platform never stores the text (the API keeps its hash and length). The names say `announce` and `intercom_*` because the HiveMind mesh already has an `intercom` frame. Typed models (`IntercomSettings`, `IntercomSpeaker`, `IntercomPolicy`, `IntercomDnd`, `Announcement`, `IntercomDelivery`, `AnnouncementList`, `IntercomTargets`, `IntercomRepeat`) in the new `thalovant.intercom`; every status is an open enum, so a value the SDK does not know is kept as sent. The text is validated before anything is sent (1-280 characters, trimmed, no control characters), as are targets (exactly one of all, speakers, rooms, groups; 50 speakers at most) and repeats (10 times at most, 5 to 120 seconds, urgent only). `wait=True` polls an urgent announcement while it is `sending`; its polls need `intercom:read`, which `intercom:send` implies, `wait_timeout` (finite, not negative) and `poll_interval` (finite, above zero) are validated before the POST, and the deadline bounds each status read as well as the sleep. A poll can fail after the announcement was accepted: reuse the `idempotency_key` to retry. A bare string as a target list (`{"speakers": "ab"}`) and a non-boolean or missing `dnd` `enabled` are refused with `ValueError` instead of being split into characters or stored as `false`.
- New errors, all `ThalovantAPIError`: `ThalovantIntercomDisabledError` (code `intercom_disabled`), `ThalovantHubUnreachableError` (502 `hub_unreachable`; the text may or may not have been spoken: read the announcement before sending again; the same `idempotency_key` replays the failed record) and `ThalovantRateLimitedError` (any 429, with `retry_after_seconds`).
- Intercom, contract amendment 2 (client-side security review). `cancel_announcement(hub_id, announcement_id)` stops an urgent announcement that is still `sending` (`POST .../announcements/{id}/cancel`, `intercom:send`): it returns the announcement with status `cancelled` and an optional `hub_confirmed` (`False` when the hub could not confirm; `Announcement.hub_confirmed` is `None` otherwise), and a 409 `not_cancellable` is the typed `ThalovantNotCancellableError`. The status type gains `cancelled`. `ThalovantHubUnreachableError.announcement_id` carries the id of the `failed` record the API stored for a 502. `announce` never uses a request timeout under 25 s (`INTERCOM_ANNOUNCE_MIN_TIMEOUT`; the API waits up to 10 s for the hub, so a 10 s client timeout could report a spoken announcement as unreachable); a longer client `timeout` is kept and every other call is unchanged. Hub, speaker (client) and announcement ids that are empty, `.`, `..`, or hold `/`, `?`, `#`, a backslash or a control character are refused with `ValueError` before any request (they were percent-escaped before; dot segments were not rejected). Docs and examples use a fresh `uuid4` idempotency key per announcement and say that the same key replays the stored result without sending (a replayed `failed` stays `failed`), that a deliberate second send needs a new key, and to read the announcement after a 502; wording no longer says "nothing listens" or that the text is "never stored" without scope.
- Intercom, the final API (platform security review). **Scope `intercom:urgent`**: an urgent announcement (`priority="urgent"`, so every `repeat`) needs it in addition to `intercom:send`; a token without it gets `ThalovantUrgentScopeRequiredError` (403 `urgent_scope_required`, a kind of `ThalovantAuthError`) before anything is spent. **Speakers** gain `kind`, `can_play` (the effective "can this connection play speech": a connection that cannot is listed but cannot receive, `ThalovantNotASpeakerError`, 422 `not_a_speaker`, with `kind` or `not_speakers`) and `policy_synced` (on the PATCH answer; the list has its own, and `unavailable_reason`, which can now be `platform`). `update_intercom_speaker` accepts only `receive`, `room`, `groups` and `dnd`; a `dnd` mapping or `quiet_hours` mapping with another key is refused. **Typed errors and `IntercomProblemCode` constants** for `urgent_scope_required`, `intercom_urgent_busy` (`ThalovantUrgentBusyError`, a kind of `ThalovantRateLimitedError`, with `scope`), `skill_not_installed`, `not_a_speaker`, `reserved_name`, `hub_locked`, `impersonation_not_allowed`, `too_many_targets` (`matched`), `intercom_unavailable` (`reason`), `intercom_disabled_platform`, `intercom_not_configured`, `managed_client` (`refused_client_refs`); `ThalovantNotCancellableError.announcement_status` names the current status. **Validation before any request, as the API does it**: the text is NFC-normalised and trimmed, 1 to 280 characters, with no `<` or `>`, no control, bidirectional or other invisible format characters (zero-width joiner and non-joiner allowed), no lone surrogates, private-use characters or separators (it replaces the control-character check; an error never echoes the text); quiet hours that are switched on need a valid IANA timezone (at most 64 characters) and `start != end`, and any given timezone is checked; a target list holds at most 50 names of 1 to 64 characters (was: speakers only); `lang` is a language tag; `idempotency_key` is at most 128 printable ASCII characters. **`announce`** exposes `Announcement.replayed` (the response header `Idempotency-Replayed: true`, kept after `wait`) and each delivery its `detail` code (`DELIVERY_DETAIL_CODES`). Scope constants `INTERCOM_READ_SCOPE`, `INTERCOM_SEND_SCOPE`, `INTERCOM_URGENT_SCOPE`. Docs say what `delivered` means (the hub handed the speech over; no playback receipt), that the platform switch ships off (`ThalovantIntercomPlatformDisabledError`) and the real stop controls. The parity reference moves again.
- Review fixes (CodeRabbit, PR 114, second round). A requests-style `session` is now read on a worker thread (`asyncio.to_thread`), not on the event loop, so the `announce(wait=True)` deadline also bounds a stalled read through such a session, and Home Assistant's loop watch stays quiet. The docs and docstrings now say what the API does: `intercom:send` implies `intercom:read` (`wait=True` needs no further scope), a replay with the same key and `wait=False` returns the stored announcement and its id without a status read, a constant key replays (same request) or is a 409 (changed request), and `cancel_announcement` is open to the owner, a manager, a plain member, an administrator and an impersonated session. A 403 that names `urgent_scope_required` is `ThalovantUrgentScopeRequiredError` even when it also says "Insufficient scopes", and a top-level `null` no longer hides an `announcement_id`, `matched` or `not_speakers` inside `detail`.
- The parity reference moves (see `contracts/sdk-parity.json` and `docs/intercom-porting.md`): a new `intercom` capability, required in Node, Go, Rust and MCP; not applicable in Kotlin, Swift, .NET and embedded-c.

## 0.11.0 — 2026-11-09

- Browser sign-in. `browser_login(scopes=None, device_name=None, open_browser=True, timeout=300.0, prompt=None)` on `ThalovantControlPlane` and `AsyncThalovantControlPlane` signs a person in through the browser on this machine: the OAuth authorization code grant with PKCE (S256) on a loopback redirect (RFC 8252). The SDK reads where to send the browser from `GET /v1/auth/native/config`, listens on `127.0.0.1` on a port the system picks, opens the consent page, and prints its address as well (`Opening your browser to sign in to Thalovant. If it does not open, visit:`). It then waits for the browser to come back to `http://127.0.0.1:<port>/callback` and exchanges the code with `POST /v1/auth/native/token`. The browser that approves delivers the code to its own computer, so a sign-in link sent to somebody on another computer delivers nothing to the sender, where a device code can be relayed. (A forwarded callback port or another user of the same computer can still complete one.)
  - The listener answers only `GET /callback`. A callback carrying another sign-in's `state`, or none, is refused with a 400 and the wait goes on.
  - The tab is told whether the sign-in worked once it has: `Signed in to Thalovant. You can close this tab.` or `Sign-in was not completed.`.
  - The token is kept exactly as a device login's: `access_token` and `token_id` are set, and `revoke_api_token()` revokes it.
  - A denial raises `ThalovantDeviceLoginDenied`, no answer within `timeout` raises `ThalovantDeviceLoginExpired`, and a refused exchange raises `ThalovantAPIError` with `detail` `invalid_grant`.
  - The code, the verifier, the state and the token never appear in an error, even when the API echoes the request back: the answer is redacted before its message is built, and the error raised is a new one with no cause or context. A callback's `error` is kept only when it is one of RFC 6749's codes.
  - No request leaves the API's origin: the control plane refuses any path that would resolve elsewhere, `/https://elsewhere/x` included. A configured `token_endpoint` with a colon or a broken percent-escape anywhere is refused, as is an `authorization_endpoint` on port 0 or with a host that is not a real hostname or IP address, so `interactive_login()` falls back to device login before the consent page.
  - `device_name=None` asks for the default (`thalovant-python-sdk on <hostname>`); `device_name=""` sends none, and keeps the hostname out.
  - A `HEAD` to the listener gets headers and no body, and the accepted tab waits for the sign-in to end however long the exchange takes. Every answered connection is drained before it closes (at most 2 s / 1 MiB), so an oversized head's 400 is not lost to a TCP reset.
- `interactive_login(method="auto")` chooses the sign-in. It signs in through the browser when the machine can show one and the API offers it. Otherwise it uses a device login (`login_with_browser`), whose code can be approved from any browser: over SSH, in CI, on Linux without `DISPLAY` or `WAYLAND_DISPLAY`, or against an API that does not offer browser sign-in yet. `method="browser"` and `method="device"` force one. Once the browser has been opened, its outcome stands: a denied or expired browser sign-in never becomes a device login.
- `thalovant.native_auth` gains the pieces browser sign-in is made of, each run against the shared vectors: `browser_authorization_url()`, `loopback_redirect_uri()`, `new_state()`, `NativeSignInConfig`, `can_open_browser()`, `default_device_name()`, `SDK_CLIENT_ID` and `DEFAULT_BROWSER_LOGIN_TIMEOUT`. `LoginMethod` names the chooser's three methods.
- Device login is unchanged: `login_with_browser`, `begin_device_login`, `poll_device_login`, `describe_device_login` and `revoke_api_token` keep their shapes and behaviour. So does `complete_native_sign_in`.
- The parity reference moves from `57c7e71f6456` to `6dfb3bb31ac7`. It gains a `browser-login` capability with `contracts/conformance/browser-login-vectors.json` (119 cases: PKCE including the RFC 7636 vector, URL construction, the configuration, the browser rule, callbacks, sign-ins over a real loopback listener, and the chooser). `device-login`'s scope matrix applies: required in Node, Go, Rust, Kotlin, Swift, .NET and MCP, not applicable in embedded-c. `docs/browser-login-porting.md` is the porting brief.
- The README's quick start signs in with `interactive_login()`.
- The parity gate reports a consumer acceptance of the wrong shape instead of stopping. `scripts/check-sdk-parity.py` read each entry of a consumer's `contracts/sdk-parity.json` with `.get`, so a `null`, a list or a string where a capability's acceptance belongs, or a list where the manifest or its `capabilities` belongs, raised `AttributeError`. `check()` does not catch that, so a whole-workspace run ended with a traceback and the consumers after the malformed one went unchecked. Each of those shapes is now a controlled error naming the consumer and the capability, beside the other consumers' results, and so are a `reason` that is not a string, `implementation`, `tests` or `vectors` that are not objects, and a path or hash in them that is not a string (it reached `root / path` and raised `TypeError`, naming neither the capability nor the file). `reference_digests` must be a list: a string there was searched as text, so one that merely contained the current digest passed. Every consumer's manifest on `main` already has the right shape, so none changes outcome. No package change: the script is not in the reference digest and `src/` is untouched. A CodeRabbit follow-up of #86.

## 0.10.0 — 2026-11-03

- Chat apps. A hub can answer in Telegram, Discord, Matrix, Mattermost or Twitch through a bridge, and the control plane now covers every owner route under `/v1/bridges`: `list_chat_app_connectors()` (the connector catalog: status, setup steps in English and French, settings form, secrets by key, targets, options, helpers), `get_bridge_networks(hub_id=None)` (what is offered and the owner's allowance; Free plans allow none), `list_bridges()`, `get_bridge()`, `create_bridge()` (a bot `token`, or the connector's `secrets`, plus non-secret `settings`), `update_bridge()` (allowed chats, mention rule, session scope, pause and resume, settings; `etag` is sent as `If-Match`), `replace_bridge_token()`, `replace_bridge_secrets()`, `list_bridge_chats()`, `send_bridge_test_message()`, `get_bridge_avatar()` and `delete_bridge()`, on `ThalovantControlPlane` and `AsyncThalovantControlPlane`. Each answer is a typed model (`Bridge`, `BridgeStatus`, `BridgeHold`, `ChatAppConnector`, `BridgeNetworks`, `BridgeAllowance`, `BridgeChatList` ...); a status reason, phase or hold reason the SDK does not know yet is kept as sent.
- `SecretValue` holds a credential and prints as `<redacted>` everywhere (`str`, `repr`, f-strings, logs); it cannot be pickled, and the SDK reads it only to build the request that sends it.
- `ThalovantAPIError.fields` names what a refusal is about, such as the settings or secrets a chat app refused (`bridge_settings_invalid`, `bridge_url_not_public` ...), never their values. Empty when the body names none.
- The parity reference moves: a new `chat-apps` capability (see `contracts/sdk-parity.json`).
- The `dev` extra caps `ovos-spec-tools` below 1.17. 1.17.0a1, released 2026-11-03, matches Cantonese (`yue`) to `zh-HK`, which this SDK's language matching and the shared listing vectors do not, so the test that sweeps both failed on every fresh dev install. The installed SDK never depended on it and is unaffected.

## 0.9.7 — 2026-10-11

- `intents()` lists in one of the hub's own languages when the language asked has no sentences there. A hub loads its `lang` and `secondary_langs` (en-US and fr-FR on most public hubs) and lists nothing under any other tag, so on 2026-10-11 a phone set to Spanish, Japanese, or German saw an empty "What you can say" on every public hub, even though the hub answered those people in its own language. After the usual-form retry, `ovos.intent.list` is now asked once without a `lang`, which names every language the hub loaded. The inventory lists in the closest of them, and `listed_in` says which one. The same language in another region comes first, then the hub's own language (from the session on the hub's reply), then the language with the most sentences. A hub that cannot answer leaves the result as it was. `as_dict()` now carries `listed_in`, and `nearest_hub_language()` is public.
- Fallback skills come from `ovos.skills.list`, the skills a hub loaded with the capabilities each one declared. `ovos.skills.fallback.list` was added in ovos-core #951 and reverted in #988 the same day, so no hub ever answered it. Every inventory spent 1.5 s waiting on it and then reported fallbacks as unknown, and skills with no intents, such as Daily Desk's memory skill, never appeared. The old query is no longer sent. `HubFallback.priority` is now `None`, because no runtime serves an order and this SDK will not make one up. Connections need `ovos.skills.list` on their allow-list, which the control plane grants. The parity reference moves (see `contracts/sdk-parity.json` and `docs/0.9.7-porting.md`).
- `intents()` asks the language's usual form when the first listing has no sentences, not only when it is empty. `nearest` retried `en-CA` as `en-US` only on an empty listing, and a listing of keyword intents alone is not empty but has nothing a person can say: the Pop Culture hub lists five Source Scout keyword intents under `en-CA` (that skill registers keyword vocabulary in 63 regional tags) and 141 intents with sentences under `en-US`, so a phone in Toronto was shown five names. Now the usual form is asked whenever the first listing has no enabled template row, and its listing is taken when it has one, or when the first was empty. A listing with a template row is still asked once, keyword names are never traded for other names, and a retry that times out or is refused keeps the names the first listing gave (it fails as before only after an empty first listing). Every port retries only on an empty listing today; the parity reference moves (see `contracts/sdk-parity.json`).
- The `dev` extra caps `bitstring` below 5. bitstring 5.0.0, released 2026-10-11, removed `BitStream`, which every hivemind-bus-client release imports while asking only for `bitstring>=4.1.1`, so a fresh `pip install -e ".[dev]"` could not import the reference client and the suite failed to collect. The installed SDK never depended on either package and is unaffected.
- An identity whose `default_master` is a `wss://` or `ws://` URL, and which names no WSS endpoint of its own, connects over WSS. `ThalovantIdentity.endpoint_for("wss")` returned nothing for it, so the client fell back to HTTPS polling. That is every identity a setup link writes: the API's identify payload carries `default_master` and no `data_plane_endpoints`, and the satellite installer writes it to `identity.json` as it is. A desktop satellite paired that way sent its hub about ten poll requests a second around the clock while the hub served WebSocket, and was counted as gone 120 s after it last spoke. An explicit WSS endpoint still wins, an `https://` master still gives none, and a hub that disables WSS still gets HTTPS. The Node, Kotlin, .NET and Swift SDKs already read the master this way; Go and Rust do not yet. The parity reference moves (see `contracts/sdk-parity.json`).

## 0.9.2 — 2026-09-30

- A skill can positively claim a fallback-tier answer. `ThalovantReply.claimed` treated any fallback-stage reply as "nothing matched," because OVOS's own fallback priority band (`match_low`, 90-101) puts a fleet's genuine last-resort skill and one that vocabulary-gates its own narrow answers in the same tier -- the pipeline id cannot tell them apart. A skill that sets `meta={"thalovant_claimed": True}` on its own `speak` (thalovant-skillkit's `speak_to`/`emit_speech` already thread `meta` onto the event) now has that checked first, before the pipeline-tier heuristic; only a literal `True` counts, only the skill's own speak event is read (never another correlated event this reply collected, `ovos.utterance.handled` included), it never rescues a reply where `ok` is `False`, and a skill that never sets it -- including the fleet's own generic catch-all -- is judged exactly as before. `THALOVANT_CLAIMED_META_KEY` is the new public constant. Seen live: a fallback-tier "turn the light off" from thalovant-skill-home went unspoken because a satellite listening without a wake word read it as the room talking, not an answer. The speak-only scoping was tightened in review, before release, after CodeRabbit caught the wider (any-event) version scanning too much on two of the eight ports. Eight new `reply-claim` vectors (`fallback-claim-asserted`, `fallback-generic-catch-all-unasserted`, `fallback-claim-false-is-inert`, `fallback-claim-non-bool-is-inert`, `fallback-claim-on-second-event-still-counts`, `assertion-cannot-rescue-a-failed-reply`, `assertion-on-an-intent-reply-is-a-no-op`, `assertion-on-a-non-speak-event-is-ignored`).
- The parity reference moves (see `contracts/sdk-parity.json`), and `docs/0.9.2-porting.md` lists what each SDK must change.

## 0.9.1 — 2026-09-29

- Device login as a registered app. `begin_device_login(..., client_id=...)` (and `login_with_browser`) sends the API's `client_id`; `HOME_ASSISTANT_CLIENT_ID` is `"thalovant-home-assistant"`. The approval screen then shows the platform's own name for the app as verified, with the device's `client_name` beside it as its label, and approving it again replaces the token the app already holds instead of counting a second against the plan. `None` leaves the field out. `describe_device_login(user_code)` reads a pending sign-in as its approver sees it (`GET /v1/auth/device/codes/{user_code}`) and returns a `DeviceLoginRequest` with `scopes`, `client_name`, `client_id`, `client_verified` and `device_name`; `client_verified` is true only for a registered app. Seven new `device-login` vectors: sending the id, leaving it out, an unknown app (400 `unknown_client`), reading a verified and an unverified request, a code nobody can approve, and a token answer whose body is not a JSON object (an error with no status).
- The Noise key follows the identity file. An identity read with `ThalovantIdentity.from_file()` or `from_config()` remembers the file (`source_path`, not identity material: never serialized, never compared), and a client given no `noise_state_dir` keeps its key and pins in a `hivemind` folder beside it -- `~/.config/thalovant/identity.json` in `~/.config/thalovant/hivemind`, where thalovant-voice and the satellite installer already keep them. The CLI kept its key in `~/.config/hivemind` while the satellite beside it used `~/.config/thalovant/hivemind`, so one identity presented two keys and the hub let in only the first (seen on a live device). The first time the new folder is used, the key this identity had in `~/.config/hivemind` is copied into it, with its hub pins, when it has met this identity's hub: copied, never moved, so no device is given a new key and locked out. The pins are copied first and the key last, and only a key already in the new folder stops the copy, so one cut short is made again the next time rather than leaving the old key without the pin that checks its hub. An identity built any other way, or read from a folder its reader cannot write, keeps `~/.config/hivemind`.
- A hub that refuses this client's own key says so. hivemind-core pins the first key a connection presents and closes, without a word, the moment an XX handshake shows it another. That close now raises `ThalovantClientKeyRejectedError`, a `ThalovantHubRefusedError`, whose message names the folder this client's key is in and where another program reading the same identity may keep its own, and says what fixes it: re-pair, or share the key folder. No handshake can recover from it, so `AsyncHubSession.run()` stops on it at once, like a changed hub key; `LinkSupervisor` has the outcome `client_key_rejected`. The same close after a KK handshake, which the hub can only complete with the key it pinned, stays a plain refusal.
- A close after the hub has spoken is a drop. A close with 1000, 1005 or 1008 within 750 ms of the handshake was a refusal whatever happened in between; now it is one only while the hub has sent nothing that decrypts under the new session's keys. A hub refuses a key before it sends anything, so a frame from it -- any transport frame, the hub's encrypted HELLO included -- shows it accepted the credentials, and a hub that then closes (the 1008 a second HANDSHAKE draws, say) is retried at once instead of climbing the refusal ladder. Kotlin already did this; `close_refuses()` takes `after_authenticated_frame`. An HTTPS poll answered 401 or 403 after the handshake is read the same way as a WebSocket close.
- Shared vectors for what was only prose in 0.9.0: `link-carrier-vectors.json` (a new `link-carriers` capability, ten cases) runs KK then XX over HTTPS polling and over MQTT, the refused client key over HTTPS included; `link-keeping-vectors.json` gains the authenticated-frame rule, the refused client key (after XX alone, and after KK then XX) and the supervisor's `client_key_rejected`; `home-link-vectors.json` gains a reply withdrawn while it waits behind another frame (over a real link: never sent late, and the link kept) and the White_Space trim edge (U+001C..U+001F, U+200B and U+180E stay; U+0085 goes).
- Fixes from the CodeRabbit review of 0.9.0:
  - A home handler that is a plain function runs on a thread, so the handler's time bounds it and it cannot stall the loop, every other request and the reply with it. It was called on the loop, where a blocking call held everything until it returned and the timeout applied only to coroutines. A coroutine function still runs on the loop; an awaitable a plain function returns is awaited within what is left of its time.
  - Those threads are the SDK's own, at most four per `answer_home_requests` subscription, and never the loop's default executor, which the transport runs its handshake steps on: a handler that ignores its time keeps its thread until it returns, so enough stuck ones would have left a reconnect waiting for a worker until its handshake timed out. A request that finds all four taken is answered `timeout` at once instead of queueing behind them. They are daemon threads, so a handler stuck for good does not hold the process open at exit, and unsubscribing waits for none of them.
  - A compressed part of a WIRE-1 binary frame inflates to at most 32 MiB, the size a reassembled Noise message is already held to, and one that would inflate further or is truncated is refused. A small frame of zeros could make the client allocate gigabytes.
  - A coroutine a handler, a subscriber or a state callback returns is kept until it ends, and its failure is logged with its traceback on the SDK's own logger. The loop holds tasks only weakly, so one could vanish while suspended, and a failure surfaced later as "Task exception was never retrieved".
  - The built-in YAML reader raises `YAMLError` for anything it cannot make a value of -- a thirteenth month, an escape past U+10FFFF, a list as a key, nesting past the stack -- so `ThalovantIdentity.from_config()` reports a bad file as `ThalovantIdentityError` instead of a raw exception.
  - The built-in YAML reader opens a quote only where a scalar starts, and skips an escaped `\"` inside double quotes: `name: bob's kitchen # home` is `bob's kitchen`, as PyYAML reads it; the apostrophe had kept the comment in the value.
  - `ThalovantAuthError`'s docstring lists the three answers it stands for -- 401, 403 "Insufficient scopes" and 423 -- and what fixes each.
- The parity reference moves (see `contracts/sdk-parity.json`), and `docs/0.9.1-porting.md` lists what each SDK must change.

## 0.9.0 — 2026-09-28

- The SDK runs on asyncio. The HiveMind v3 transports (WSS and HTTPS) and the control-plane client are written on `asyncio` and `aiohttp`. `AsyncThalovantClient` and the new `AsyncThalovantControlPlane` are the implementation; `ThalovantClient` and `ThalovantControlPlane` run it on a private event-loop thread each, so a script or a satellite calls them exactly as before. Every public name, signature and behaviour of 0.8.7 is kept: `scripts/public_api.py` dumps the public API of both versions and finds no breaking difference. Sync handlers still run off the loop, on a `thalovant-handlers` thread, because thalovant-voice calls the client from inside a handler while its main thread waits in `ask()`.
- Two dependencies: `aiohttp>=3.11` and `cryptography>=48.0.1`. The Noise handshake (XXpsk2 and KKpsk0, ChaChaPoly and AESGCM, the argon2id key), the HiveMind message and binary framing, and the language matching the intent listing took from ovos-spec-tools are now written in the SDK. Each is tested against the library it replaces, which stays in the dev extra for that purpose. hivemind-bus-client, ovos-bus-client, ovos-utils, poorman-handshake, websocket-client, requests, PyYAML, paho-mqtt and ovos-spec-tools are no longer installed: a fresh install is 14 distributions and 29.7 MB, down from 48 and 49.7 MB. MQTT is `thalovant[mqtt]`. The config file is read by a small built-in reader, or by PyYAML when `thalovant[yaml]` is installed. The core resolves under Home Assistant's constraints, both 2026.9.4 (cryptography 48.0.1) and dev (cryptography 50.0.1), on Python 3.14 for x86_64 and aarch64.
- Keys and pins stay in the same files, in the same format. An existing identity keeps its pins and reconnects with KKpsk0; nothing is migrated.
- A link the hub drops comes back by itself, as it did when hivemind-bus-client ran the WebSocket: a first redial after about five seconds, jittered, doubling to a minute. A client that only listens gets its events back after a hub restart. A call made meanwhile reconnects at once. `auto_reconnect=False` turns it off; each attempt is logged at DEBUG.
- Nothing blocks the caller's event loop. Identity files, the argon2id derivation and the CA bundle are handled on the executor, and aiohttp and cryptography are imported on first use. `tests/test_blocking_guard.py` runs a conversation, a reconnect, an `AsyncHubSession` and a control-plane call on a debug loop and fails on any file open, `stat`, sleep or DNS lookup made on the loop's thread. `import thalovant` takes 68 ms instead of 114 ms.
- `AsyncHubSession` is `HubSession` on asyncio. `connect()` makes one attempt. `run()` keeps the link `connect()` opened, redials after a drop on the 10/20/40/80/120 s ladder, and retries a refusal for `refusal_grace_seconds` (600 s), since a connection is refused until its hub admits it, before raising `ThalovantHubRefusedError`. `on()` subscriptions follow every client it builds, and `on_state_change()` reports the link going up and down. All of it logs at DEBUG.
- Device login in single steps: `begin_device_login()` returns the code to show, and `poll_device_login()` asks once. It returns the token or raises `ThalovantDeviceLoginPending` (with the next `interval`, lengthened by every `slow_down`), `ThalovantDeviceLoginExpired` or `ThalovantDeviceLoginDenied`. `revoke_api_token()` revokes the token the client signed in with, and `get_profile()` reads the signed-in account.
- `create_client_identity(..., connection_type=...)` sends `spec.connection_type` and holds the API to it. A 422 about the field, or a connection that comes back as another type, raises `ThalovantUnsupportedConnectionTypeError`; in the second case the connection is deleted first, so nobody is left with an ordinary satellite they did not ask for. A plan limit raises `ThalovantPlanError`, and a hub that already has its Home Assistant link raises `ThalovantAlreadyLinkedError` with that link's `client_id`. The result carries the API's `operation`, and `wait_for_admission()` waits on it until the hub admits the connection. It raises `ThalovantAdmissionFailedError` on a platform failure and `ThalovantAdmissionTimeoutError`, a `ThalovantConnectionError`, when the wait runs out. `list_clients()`, `get_client()` and `delete_client()` (which reads the `etag` itself and retries once on HTTP 412) complete the set.
- `client.reply(event, msg_type, data)` answers an event back along the route it came in on (OVOS-MSG-1 §5.2). Inbound bus messages keep their routing context for this, with `hivemind_verified_source_peer` removed as HiveMind does.
- The Home Assistant link: `answer_home_requests(session, handler)` answers each `thalovant.home.request` at most once, and never after the hub's ten seconds, as a reply. The speech is plain text, and a handler that raises, runs out of time or answers outside the contract produces an `error` answer carrying an `error_code`, so the hub speaks its own sentence in the device's language.
- New errors, each a subclass of the error 0.8.7 raised in the same place: `ThalovantAuthError` (401, 423, and 403 for missing scopes), `ThalovantPlanError` (402, and 403 `plan_limit`), `ThalovantAlreadyLinkedError`, `ThalovantUnsupportedConnectionTypeError`, `ThalovantHubRefusedError`, `ThalovantAdmissionTimeoutError`, `ThalovantAdmissionFailedError` and the three device-login errors.
- `ThalovantControlPlane(session=...)` still sends through a requests-style session. An `aiohttp.ClientSession` belongs to `AsyncThalovantControlPlane`, which uses the caller's session as given and never closes it; the sync class refuses one with a `TypeError` that says so. Environment proxies (`HTTPS_PROXY`, `HTTP_PROXY`, `ALL_PROXY`, `NO_PROXY`) and CA bundles (`REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE`, `SSL_CERT_FILE`) apply to WSS as well as HTTPS. `.netrc` is never read.
- Four new capabilities in the parity contract, each with language-neutral vectors in the `api-errors` format: `device-login`, `connection-kinds`, `connection-admission` and `home-link`. The reference moves to `2460eb90bd56`, and every consumer must re-review it. `docs/home-link-porting.md` is the brief for the other SDKs.
- The cryptography floor is 48.0.1 on every platform, down from 50.0.0. 50.0.0 fixes GHSA-g6cj-pr64-35w5 in PKCS#7 EnvelopedData decryption, which the SDK never calls; everything it uses (X25519, ChaCha20-Poly1305, AES-GCM, argon2id) is in 48.0.1. Home Assistant 2026.9 pins cryptography==48.0.1, so the higher floor made the SDK uninstallable there. An application that uses PKCS#7 itself should require the fixed version on its own. Intel Macs keep their `<49.0.0` bound. Before 50.0.0, argon2id holds the GIL while it derives (measured: about 0.12 s), so with those versions the first connection to a hub pauses an asyncio loop that long even though the SDK derives on the executor; the key is cached afterwards, so it happens once per identity and hub. The blocking guard allows exactly that pause on those versions and nothing else.
- A control plane that cannot be reached -- DNS, TCP, TLS, a proxy, the request's timeout -- raises `ThalovantAPIUnreachableError`, a `ThalovantAPIError` (what 0.8 raised, so existing handlers still catch it) and a `ThalovantConnectionError`, so a caller can tell "try again later" from "the API said no". The message is unchanged. A request that could not be formed, such as a malformed URL, stays a plain `ThalovantAPIError`. `wait_for_admission()` passes it through as it is instead of calling a lost API a failed admission.
- Fixes from porting the link to .NET, each with a test, and a shared vector where one applies:
  - A 422 means "this kind of connection is not supported" only when its `detail` or `code`, or a validation error's `loc` or `msg`, names `connection_type`. The whole body was searched before, and a validation error echoes the request -- `spec.connection_type` included -- as its `input`, so any 422 about the spec read as unsupported. Two new `connection-kinds` vectors.
  - `wait_for_admission()` (and `wait_for_operation()`) rides out a 429 for the `retry_after_seconds` the API names, read at the top of the problem or inside its `detail` object, and times out at once when that is longer than the time left. A Free plan allows 60 requests a minute, and a wait ended as a failed admission over one of them. Two new `connection-admission` vectors.
  - Revoking the token in use is idempotent, as its docstring said. A token already revoked cannot authenticate its own revoke, so the API answers 401; that now counts as revoked, the token is forgotten, and revoking again sends nothing until the next sign-in. Revoking another token by id still raises the API's answer. A new `device-login` vector.
  - `login()` and `complete_native_sign_in()` set `token_id` from their own answer, as a device login already did. A password sign-in after a device login left the device token's id behind, so a later default revoke reached a token the client no longer used.
  - Every duration in the four new vector files is whole milliseconds (`timeout_ms`, `poll_interval_ms`, `sleep_ms`, `reply_timeout_ms`): only whole numbers compare equal across languages in the conformance record, and fractional seconds broke the .NET recorder. The API's own `retry_after_seconds` stays as the API sends it.
- The final reference round, from all eight ports, each with a test and a shared vector where one applies:
  - Refusals. A Noise handshake message that does not authenticate (a wrong password) raises `ThalovantHubRefusedError`, as a hub closing on an unknown key did. A hub key that is not the pinned one raises the new `ThalovantHubKeyChangedError`, a `ThalovantConnectionError` and not a refusal. A KK attempt that fails -- its answer does not authenticate, or the hub closes on it -- is followed at once, inside the same connect, by one XX attempt, because only XX tells a changed password from a changed hub key; before, KK was repeated for as long as the pin lasted.
  - Keeping a link up, specified for every SDK in the new `link-keeping-vectors.json`: a close with 1000, 1005 (a close frame with no status included; aiohttp reports it as 0) or 1008 during the handshake or within 750 ms after it is a refusal, and a transport may learn the code up to 250 ms late; every other close is a drop. The close between the hub's HELLO and its offer is no longer an exception. `AsyncHubSession.run()` follows `LinkSupervisor`, a pure function of outcomes and time: a drop dials again at once, a failure waits the 10-120 s ladder, refusals are retried until they have lasted 600 s, and a changed hub key stops `run()` at once instead of retrying.
  - Admission. A 401 or 403 while waiting is raised as the API's own error (`ThalovantAuthError`), not as a failed admission; any other refusal of the wait keeps its `status_code`, `code`, `detail` and `problem` on `ThalovantAdmissionFailedError`. No operation read runs past the wait's deadline. The operation link's origin is compared by scheme, host and port. An API out of reach stays `ThalovantAPIUnreachableError`. A 429 is waited out for `retry_after_seconds` -- the API puts it inside the problem's `detail` object -- else the `Retry-After` or `RateLimit-Reset` header, since the API's own rate limiter answers in plain text with only the latter; `ThalovantAPIError.retry_after_seconds` carries it for every call. Waits never end early on a coarse clock. The timeout message ends "it may still admit it later".
  - The home link. The reply is bounded by what is left of the hub's ten seconds, so it is never sent after the hub has given up; `answer_home_request()` returns `None` when there was no time left, and a handler that ignores cancellation no longer holds the answer back. A request with a destination and no source gets a reply with no destination, instead of one addressed to its own sender. `strip_ssml()` removes only real tags, comments and processing instructions: "5 < 6 and 7 > 3" used to become "5 3". Speech decodes one portable set of references -- numeric, the five XML entities and `&nbsp;` -- instead of HTML5's whole table, and collapses Unicode White_Space.
  - Device login leaves an empty scope list out of the request: the API answers `[]` with a 422, and a missing field asks for its default.
  - `check-sdk-parity.py` reads each consumer file in its own language: a Rust lifetime (`&'static str`) was taken for an opening quote and hid every vector name after it, and `#[test]` and raw strings `r#"..."#` for comments.
- Fixes from the Kotlin and Swift reviews of the final round, none of which changes a shared vector:
  - `strip_ssml()` is a single linear pass. Its tag regex backtracked on an unclosed tag followed by spaces -- 800 spaces took 0.8 s, 1,600 took six -- and the text comes off the network. The scanner follows the documented rule exactly (checked against it on 300,000 random inputs), which the regex did not quite. `speakable()` resolves nested optional parts and groups in one pass as well: it took a pass per level, and a hub pattern nested 16,000 deep took two seconds. Its output is unchanged (checked against the old passes on 400,000 inputs).
  - A revoke forgets the token only if it is still the one revoked: a sign-in that finished while the revoke was on its way keeps its new token.
  - A close that lands between the end of the handshake and `connect()` returning is read as it would be a moment later: a refusal code is a refusal, raised at once. It used to leave `connect()` waiting out its whole deadline and then report a timeout.
  - Speech trims White_Space only; `str.strip()` also took U+001C..U+001F.
  - Stopping a client's loop -- which a garbage collection does, through the finalizer of a client nobody holds, on whatever thread it runs -- no longer waits when that thread runs an event loop or the SDK's handlers. A collection on one client's loop thread could stand that loop still for seconds per dead client.
  - KK then XX on every carrier: MQTT now follows a KK attempt whose answer does not authenticate with one XX attempt in the same connect, as the WebSocket and HTTPS transports do, and its refusals and changed-key errors keep their classes instead of becoming a plain "MQTT Noise handshake failed". Over HTTPS, a request answered 401 or 403 is a refusal (`ThalovantHubRefusedError`), as a WebSocket upgrade answered 401 or 403 already was, and during a KK exchange it too is followed by XX.
  - A reply withdrawn while it waited behind another frame is no longer sent late: the wait for the send lock can be cancelled, and only a frame already being written is finished. Before, the whole send was shielded, so a home reply withdrawn at the hub's bound still went out once the lock came free. Withdrawing leaves the link as it was.
  - A device-token poll answered 2xx with a body that is not a JSON object carries no status, like one that is an object with no token (`device-login-vectors.json` records that case with status null); it used to carry 200.
- `mypy --strict` and ruff pass and run in CI. The test suite fails on any warning, and passes on Python 3.10 to 3.14. The 3.10 job runs it at the declared floors, aiohttp 3.11.0 and cryptography 48.0.1, and `tests/test_dependency_floor.py` keeps the floors, the CI pins and what that job installs in step.

## 0.8.7 — 2026-09-26

- `ThalovantAPIError` carries what the API said, not only the line built from it. `problem` is the whole error body parsed, when it is a JSON object; `code` is its machine-readable code; `detail` is its sentence whole, exactly as sent. The message was the only place any of this reached a caller, and it is cut at 200 characters: a `platform_image_required` refusal names every image each refused key may be instead, which is longer than that, so the list a caller needed was the part cut off -- and `refused_images`, `allowed_images` and `allowed_repositories` never reached anybody at all. The same held for every structured refusal, `plan_limit`'s `resource`, `limit` and `used` included. The message itself is unchanged, and still never repeats a value the body echoed back from the request.
- `code` and `detail` are also read from inside a `detail` that is itself an object -- FastAPI's own envelope, which the API's Problem+JSON handler normally lifts -- as the Kotlin, Swift and .NET SDKs already did for one or the other.
- New `api-errors` capability in the parity contract, with `contracts/conformance/api-error-vectors.json`: thirteen responses, from the image and plan refusals the API sends to a body that is HTML, empty, or JSON that is not an object. Every SDK and the MCP server run them through their real HTTP path and record what they produced.

## 0.8.3 — 2026-09-18

- A refusal ends an `ask()` at once instead of letting it run to the deadline. The hub sends `hive.policy.denied` the instant it refuses, built with source and destination context only -- no request id -- so the request-id gate dropped it and the ask waited out its whole budget. Production showed pairs of denials 13.4 s apart behind "your hub did not answer in time", about a question the hub had refused at once and explained. A denial with no request id is now taken when it names the type this ask sent **and** this ask is the only utterance the client has out; with a second ask or a query in flight either could be the one refused, so neither takes it. A fire-and-forget utterance -- `send_utterance()`, `send_action()`, `send_code()`, or `emit()` of `recognizer_loop:utterance` -- has no reply to wait on, so it counts as in flight for `UNTRACKED_UTTERANCE_GRACE_SECONDS` (10 s) after it is sent -- recorded once the connection is up and immediately before the publish, since connecting can take seconds and starting the window on a handshake would leave a denial to land after it; a connect that fails records nothing, and a publish that errors keeps its record, because the transport can fail after the hub already holds the frame: its refusal could arrive while an ask waits.
- A refusal raises `ThalovantPolicyDeniedError` from `ask()`, not a bare `ThalovantRuntimeError`. It already existed, and `intents()` already raised it; `ask()` never did.
- `ThalovantPolicyDeniedError.quota` is a `ThalovantQuota` -- `period`, `limit`, `used`, `reset_after` -- when the refusal is `intent_quota_exceeded`. The quota policy sends all four; an app could only say "refused" to somebody who had simply used up the day.
- A refusal on a quota the hub sent no numbers for says so, rather than claiming "all questions used".
- Quota counts are never negative, and never past a signed 64-bit integer: a negative limit, usage or reset time reads as 0, so an app cannot say "-1 of -5 questions used".
- The refusal's message fits the refusal. It told everybody to "allow this connection to publish `recognizer_loop:utterance` in the dashboard", which is the fix for an allow-list and no help at all for a spent quota or for `backend_unavailable` -- a hub whose assistant is down, which arrives under the same event name.
- An unmatched intent raises `ThalovantUnansweredError`, carrying what the person said -- both event names put the input in the event's text, and the old read of `reason`/`error` left `said` empty. `ovos.intent.unmatched` (`complete_intent_failure` from older hubs) is the hub understanding the question and having nothing for it -- neither a refusal nor a fault -- and as a runtime error a caller could only report that something failed.
- New `refusal` capability in the parity contract, with `contracts/conformance/refusal-vectors.json`: eleven classification cases taken from the wire shapes hivemind-core and the intent-quota policy actually send, and seven correlation cases. Kotlin shipped this behaviour alone in 0.7.9, with nothing in the contract to say any other SDK owed it.

## 0.8.2 — 2026-09-16

- Deliver every binary payload type, not two of six. `hivemind-bus-client` surfaces `TTS_AUDIO` and `FILE` and logs "Ignoring received untyped binary data" for the other four, so `RAW_AUDIO`, `NUMPY_IMAGE`, `STT_AUDIO_TRANSCRIBE` and `STT_AUDIO_HANDLE` reached no subscriber. `on_binary()` now sees all of them, and a payload type nobody has named yet arrives rather than disappearing.
- Bound `cryptography` below 49.0.0 on Intel macOS. The comment beside the marker already said x86_64 wheels stop after 48.0.1; the constraint did not enforce it, so a resolver could pick 49.x or 50.x -- `macosx_11_0_arm64` only -- and fall back to an sdist needing a Rust toolchain no desktop has.
- Make the parity contract ask the reference for the evidence it asks of every consumer. A capability that names conformance vectors must name a test here that reads them, every vector file must belong to a capability, and a consumer declares where it keeps each vector so its copy is pinned to this one. Naming a test was enough before, which is how `binary` shipped answering two of the six payload types its own vectors describe with every gate green.
- Let a reference and its consumers roll out in either order. A consumer can only ever have signed a digest already published here, so demanding the candidate's deadlocked every reference change against nine repositories. A previously published digest is now a rollout state: printed on every run, refused by `--release`, which the release and publish workflows now actually pass.

## 0.8.1 — 2026-09-16

- Run an `async def` subscriber passed to `AsyncThalovantClient.on_hive()` or `on_binary()` on the loop it subscribed from. The transport calls subscribers on its own receive thread, so an async handler invoked there returned a coroutine nobody awaited: it never ran, and the only sign was a warning at interpreter exit. `on()` has always hopped back to the loop; these two now do the same.
- Hand each binary subscriber its own frame. `ThalovantBinary` is frozen, but freezing a dataclass does not freeze the dict inside it, so one subscriber editing `metadata` handed the next a value the hub never sent.

## 0.8.0 — 2026-09-16

- Speak the rest of the HiveMind protocol. A hub is a *hive*, not a star: besides the conversation traffic `ask()` owns, it relays frames aimed down at every child, walked across the whole hive, sent up to a parent, addressed node to node, and a mailbox peers use to find each other through NAT. Our hub implements all thirteen HiveMind message types; this SDK implemented five, and the transport dropped the rest off the end of its dispatch with no branch and no log line. `on_hive(kind, handler)` listens to all five mesh kinds, and `propagate()`, `escalate()` and `broadcast()` send. A refusal is a disconnection rather than an error -- a hub's HELLO says nothing about what a client may do, so nothing can check first; `broadcast()` documents that it needs admin standing and the `can_broadcast` grant.
- Receive binary frames. This is how a hub answers `speak:synth`: it renders the utterance and sends the audio back, so a client with no synthesiser of its own can still speak, and it is how a file arrives. The library decodes these and calls `bin_callbacks`; nothing was passing one, so every frame met "Ignoring received binary TTS audio" and was discarded. `on_binary(handler)` delivers a `ThalovantBinary` carrying the bytes, the payload kind, and the metadata beside them. Both wire formats were checked against the hub's own `hivemind-bus-client` (1.1.1a1, which is not the version resolved here).

## 0.7.8 — 2026-09-15

- Resolve the conversation key the same way on both sides of the carry. A session id is accepted in three places -- the `ask()` argument, `context["session"]`, and a top-level `context["session_id"]` -- and a turn is filed under whatever the request resolves to, but the lookup read only the nested one. A caller using the top-level shape stored its turn under that id and looked it up under `None`, so 0.7.7's carry never happened for it and nothing said why.

## 0.7.7 — 2026-09-15

- Carry a conversation between turns. A hub keeps nothing for a *named* session -- OVOS-SESSION-2 §2.2 makes the orchestrator stateless for those, so the carrier a client sends is the whole snapshot and everything the last turn activated is discarded the moment it ends. `ask()` now keeps the session the hub returns on `ovos.utterance.handled` and sends it with the next utterance in that session, so the converse pipeline has a skill to poll and a follow-up reaches whoever answered before. Measured against production (ovos-core v1.3.0): "Fais un prout" was claimed by the fart skill and "Encore un" a minute later was not -- it reached the fallback, because the converse list arrived empty; sending the session back makes the same utterance come back as `skill.converse.response` from the fart skill. Only conversation state travels (`CONVERSATION_SESSION_FIELDS`): the caller's own per-turn settings are never overridden by a remembered one -- a satellite that decides the language per utterance keeps deciding it -- and live device flags are not replayed.

## 0.7.5 — 2026-09-14

- Install on Intel Macs again: the cryptography floor stays at 50.0.0 everywhere a 50.x wheel exists and admits 48.0.1, the last release with x86_64 macOS wheels, on `darwin`/`x86_64` only. GHSA-g6cj-pr64-35w5 concerns PKCS#7 EnvelopedData decryption, which nothing in the SDK or the hub-client tree calls.

## 0.7.4 — 2026-09-13

- Preserve the reply claim, pipeline and skill metadata added by PR75; ignore malformed non-string stamps consistently across SDKs and bind shared reply-claim vectors to the automated contract.

- Require HiveMind bus client 1.1.9a1, which delivers inbound BUS events once after protocol processing (upstream #251/#252). Remove the temporary object-identity suppression so custom transports can reuse message objects without losing events. CI tests the dependency floor and current dependency resolution.

- Keep Unicode question detection consistent on Python 3.10 through 3.14, including marks absent from older interpreter Unicode databases.

- Stop replaying ambiguous `HubSession.ask()` failures; callers retain responsibility for retrying actions. Serialize warm/foreground admission with shutdown and retain failed cleanup for retry.
- Validate cache shapes and keys, bound cache reads, use unique private atomic writes, and preserve explicit intent language order across JSON serializers. Existing version-1 caches remain readable.
- Add executable cross-SDK question/inventory conformance and bind it to the reference contract. Gate PR/release parity against all eight SDKs and MCP, with scheduled dependency drift checks.

## 0.7.3

- Synchronize the listen overflow regression with completion of the producer flood (PR #76).

## 0.7.2 — 2026-09-13

- Add advisory reply claim status and ordered pipeline/skill identifiers for callers that distinguish intent matches from fallback answers.

## 0.7.1 — 2026-09-13

- `HubSession`: a subscription the client refuses is not queued for every client after it, and a fresh client that cannot carry the subscriptions is closed and counted as a failed attempt rather than leaked half-wired. `emit()` no longer retries after a dead socket: an event can reach the hub before the response does and carries nothing a hub could deduplicate on, so the caller's outbox owns the retry; the dead socket is still dropped. `preferred_origin` takes the process-wide resolver one block at a time, so two overlapping blocks cannot restore each other's wrapper.

## 0.7.0 — 2026-09-13

- `thalovant.session.HubSession` keeps one long-lived hub session by the policy the appliance measured: a client rebuilt when it breaks and the call retried once, an unattended retry ladder from ten seconds to two minutes, a liveness probe every minute while held and every five seconds while not, and subscriptions made with `on()` wired onto every client the session builds. `OriginPreference` tries one address (a LAN origin) before the public path with its own handshake budget and a five-minute cooldown after a failure; `preferred_origin` and `hub_hostname` come with it. Moved from the voice satellite and the custos connector, which each kept a copy and each got a detail wrong once.
- `thalovant.inventory`: the presentable skill inventory (`Inventory`, `Skill`, `Intent` with per-language examples), its on-disk cache (`InventoryCache`, an hour, atomic writes, 0600), and the listing helpers `friendly_title`, `humanize`, `common_affix`, `strip_affix`, `sort_key`, `languages_present`. Moved from the voice satellite's listing.
- `thalovant.listing.asks` is the language package's `asks` (thalovant-languages 0.3.0), the same answer the fleet's fallback skills use; the SDK no longer carries its own copy.

## 0.6.12 — 2026-09-13

- A subscription made with `on()` is handed each inbound message once. hivemind-bus-client (through 1.1.8a1) emits every inbound BUS payload on its internal bus twice, once directly and once through the protocol's `handle_bus`, the same object both times: with one client and one subscription the custos node still answered every shadow request twice. The wrapper now drops a delivery whose object is the one it just handled.

## 0.6.11 — 2026-09-13

- Serialize subscription registration and removal with reconnect restoration. Concurrent `on()` calls register once on the new session, and closing a subscription during reconnect keeps it closed. Subscription edits remain available while the transport connects.
- Do not retain failed `on()` registrations for future reconnects.

## 0.6.10 — 2026-09-13

- 0.6.9 put a client's subscriptions back on every connect that was not a reuse, and a connect that found the session already reopened by the library registered them a second time: on the flapping hub link of 2026-09-13 the custos node answered each shadow request twice within minutes of deploying. The transports now expose a session token that changes only when a new session is opened, the client re-registers only then, and re-registering removes the handler first.

## 0.6.9 — 2026-09-13

- A subscription made with `on()` now outlives the transport session it was made on. The transports register handlers on the client object they hold, and `emit()`, `ask()` and the reconnect helper replace that object when the hub link drops, so a handler wired once went quiet at the first hiccup and nothing said so: the custos node's shadow responder received every request for twelve hours and answered none. The client keeps its live subscriptions and puts them back on every new session; a closed subscription stays closed.

## 0.6.8 — 2026-09-12

- The listing reads `thalovant-languages` 0.2.0, which derives 270 languages from Universal Dependencies, CLDR and Unicode instead of describing two by hand. A Spanish or German phrase is now set with its own question mark; a language nothing describes still prints bare.

## 0.6.7 — 2026-09-12

- 0.6.6 attached its filter to the `OVOS` logger, which ovos-utils never uses for a deprecation: it names that logger after the call site, one per site, with its own handler and no propagation. The filter now rides the library's logger factory, so every logger it hands out under its name carries it, and the hub-shape deprecation is gone from the satellite's journal and the connector's. Measured on the node before the change: three lines per question.

## 0.6.6 — 2026-09-12

- The OVOS client library logs a deprecation for every session it reads whose location is in the retired nested shape, and the hub's own sessions arrive that way on every reply. The WSS transport drops that one record at the library's logger; every other warning still goes through. Three lines per question in a voice satellite's journal, and nine an hour in a connector's, was noise about something no client can change.

## 0.6.5 — 2026-09-12

The listing half of what the voice satellite knew about languages, so that
`thalovant intents --speakable` and `thalovant-voice intents` print the same
sentences from one implementation.

- `thalovant.listing`: `as_sentence(text, lang)` sets a rendered pattern the way a person reads it -- capitalised, closed with a question mark where the language's rules say it asks, left bare where they say nothing; `rank(phrases, lang)` orders registered phrases best first (whole sentences before prefixes waiting for an entity, sentences before patterns with a slot, the fullest phrasing first). Every word a rule turns on comes from the `thalovant-languages` package (the `listing` extra), one file per language shared with the voice satellite; the SDK itself carries no language data, and without the extra a listing prints capitalised, bare lines.
- `speakable(pattern, slots=None, lang=None)` fills a slot from the language's own examples when the caller names none: `{level}` reads "fifty" in English and "cinquante" in French.
- `HubIntent.examples()` ranks by `listing.rank`, takes `sentence=True`, and counts what it returns rather than what it tried, so a pattern that renders to nothing no longer uses up a place. `phrases_for(lang)` matches languages the way the rest of OVOS does (`ovos_spec_tools.language`): `fr` finds `fr-FR`.
- `thalovant intents --speakable` prints sentences.
- New dependency `ovos-spec-tools[langcodes]` (the matcher the rest of OVOS uses); the language data itself is the `thalovant[listing]` extra, `thalovant-languages`.

## 0.6.4 — 2026-09-12

- Require Requests 2.33.0 and cryptography 50.0.0 or newer to exclude known vulnerable versions. CI exercises those floors on Python 3.10 and audits both runtime and documentation dependencies.

- Snapshot nested configuration changes and personas before the first merge read. Concurrent caller mutation cannot change the payload between revision-conflict retries.
- Copy the request session even when no pipeline hint is supplied.
- Clarify that guarded configuration merging requires hubs:read and hubs:write scopes plus a paid plan.

## 0.6.3 — 2026-09-12

- Prevent concurrent runtime configuration merges from losing unrelated changes. Read the configuration revision, send conditional PUT, and reread/remerge the original delta on HTTP 412, with at most three write attempts. Network failures and other statuses are not retried.
- Safe merges require an API exposing configuration revisions and conditional PUT. Older servers fail without a write; `merge=False` retains unconditional PATCH replacement.
- Expose `ThalovantAPIError.status_code` for HTTP failures.

## 0.6.2 — 2026-09-12

- Preserve complete-phrase priority when rendering speakable intent examples before applying a result limit. Deduplicated examples retain the best priority of their original patterns.

## 0.6.1 — 2026-09-12

What a voice client needs, moved in from the Custos satellite, which had
built each of these for itself against the SDK's public surface.

- `ThalovantClient(self_signed=...)` reaches the HTTPS and WSS transports through the client factory. Certificate checking stays on by default; a client that wanted to say so no longer has to build its own transport.
- `ask(stt_lang=, pipeline=, location=)` on both clients, merged into the request context by the new `request_context()`: `stt_lang` is the hub's highest-priority language hint (the one a recogniser decided), `pipeline` names the intent stages under `session`, and `location` — built by the new `build_location()` — is sent at the request level, where it outranks the hub's own configured place.
- Embedded skill sounds. `ask()` now subscribes to `mycroft.audio.queue` (`EVENT_AUDIO_QUEUE`) for the request and keeps those events in order with the speech: `reply.media_events`, `reply.has_audio`, `event.is_audio`, `event.has_audio`, and `event.audio_bytes()` decode the bounded hex clip; a clip over 4 MiB, or a reply over 16 MiB of clips, is left out and counted in `reply.dropped_media`. Clips arrive within the settle window, so a client that plays them wants `reply_settle_seconds` above zero.
- `reply.lang`: the language the hub answered in, from the first event that names one, also in `as_dict()`.
- `speakable(pattern, slots=None)` renders an intent pattern as one sentence a person could say — optional parts dropped, alternations collapsed, slots filled from `slots` or named — and `HubIntent.examples(..., speakable=True, slots=...)` and `thalovant intents --speakable` use it.

## 0.6.0 — 2026-09-12

- Add shared-runtime hub skill history with bounded limits.
- Correct hub skill documentation: changes affect every hub sharing the runtime group.

## 0.5.16

- Reject malformed rows in hub skill listings instead of silently reporting incomplete state.
- Check the hub skill polling deadline before each operation request, including after a delayed sleep. No new poll starts when the wait budget has expired.
- Preserve the accepted operation ID when an operation read fails, without retrying the read or replaying the write. Retain sanitized API errors as causes and suppress raw network or custom exception details.
- Include the accepted operation ID in terminal failed/timed-out errors even when the operation supplies its own error detail.
- Correct CLI `--wait` help to cover both installation and removal and describe failed operations as errors.

## 0.5.15

- Add hub-scoped skill management on the control plane: `list_hub_skills`, `install_hub_skill`, `update_hub_skill`, and `remove_hub_skill` address one hub by id over `GET`/`POST /v1/hubs/{hub_id}/skills` and `PATCH`/`DELETE /v1/hubs/{hub_id}/skills/{skill}`. Listing returns a typed `HubSkillList` envelope (`hub_id`, `runtime_group_id`, `observed_at`, `source`, runtime phase and message, and `data` rows with the requested, installed, observed, and latest versions, `update_available`, `active`, and a `state` of `pending`, `installed`, `failed`, `removing`, `drifted`, `quarantined`, or `unmanaged`). The writes return a typed `HubSkillOperation` from the API's HTTP 202 (`operation_id`, `hub_id`, `runtime_group_id`, `skill`, `version`, `previous_version`, `state`); installing at another version performs an update. `wait=True` polls the operation every two seconds until it converges (`installed` or `removed`), raises `ThalovantAPIError` with the operation's error when it fails, and `ThalovantTimeoutError` after `timeout` seconds (default 120). Listing needs `hubs:inspect`; the writes need `hubs:write` and a paid plan.
- Keep the RFC 7807 problem `code` of a failed control-plane request in the `ThalovantAPIError` message, appended after the detail (for example `HTTP 409: Skill version already installed. (skill_version_already_installed)`), so callers can branch on `skill_version_already_installed` or `hub_without_runtime_group` without parsing prose.
- Add `thalovant skills list|add|update|remove --hub <id>` to the CLI, authenticated with `THALOVANT_API_TOKEN`/`--token` against `THALOVANT_API_URL`/`--api-url`, with `--version`, `--wait`, `--timeout`, and the global `--json`.
- Export `HubSkill`, `HubSkillList`, `HubSkillState`, `HubSkillOperation`, and `HubSkillOperationState`. Route paths and result types live in one block in `thalovant.control`.
## 0.5.14

- Compare validated Noise pins by their hexadecimal key value, accepting uppercase and lowercase spellings of the same authenticated server key. Reconfirming an existing pin preserves the identity file unchanged; a different key still fails closed.
- Add real TLS/Noise regressions for uppercase pinned KK reconnect, encrypted replies, and rejection of an authenticated replacement key without changing saved trust.

## 0.5.13

- Require an actual definition before ignoring partial describe timeouts within or across batches. Fully answered empty/unknown-intent responses remain successful.

- Preserve an initial listener setup failure when the deadline retires its subscription first; timeout no longer races into a clean end-of-stream. Caller cancellation and normal post-setup expiry retain their behavior.

- Strip normalized legacy crypto-key fields from bootstrap requests before an API error can echo them; retain reference fields and unrelated spec metadata.

- Preserve describe-batch timeouts when earlier replies contain no usable definitions. Unknown individual descriptions still return an empty result.
- Normalize secret-bearing field names in default bootstrap output, preserving explicit persistence and reference fields.
- Reject overlapping Ask calls with the same request ID and overlapping Query calls with the same query ID on one client before either can mix replies. Reservations retire with their collectors; distinct generated IDs remain the default.
- Correct hub-create retry guidance, example ordering, runtime-config concurrency limitations, and historical release notes found in older CodeRabbit reviews.

## 0.5.12

- Accept the upstream HTTP disconnect endpoint's exact `{"error": "Already Disconnected"}` acknowledgment so an explicit close retry can finish after successful remote cleanup lost its response. Other errors, contradictory replies, and non-success HTTP statuses still retain admission.
- Add a real TLS/Noise lost-response retry regression, successful idempotent close and XX-to-KK reconnect checks, and endpoint-specific rejection tests.

## 0.5.11

- Require a positive HTTP disconnect acknowledgment before releasing admission. Preserve the failed session and replica cookie for explicit close retry; close and wait_closed report failures, and reconnect stays blocked until cleanup succeeds.
- Serialize HTTP admission publication against cancellation and close, preserving remote-session ownership when a connect response arrives late. Retain the primary connection failure while exposing cleanup errors separately; successful WSS/MQTT cleanup remains idempotent.
- Sanitize HTTP request exceptions and refuse to copy arbitrary server error bodies into diagnostics. Add real TLS/Noise regressions for refused, empty, malformed and contradictory acknowledgments, pending admission, concurrent cleanup, sync/async failure observation, explicit retry and XX-to-KK reconnect.

## 0.5.10

- Preserve a healthy pending write after a reply completes; lifecycle ownership and the original send deadline still prevent premature reuse.

- Apply one deadline to direct query connection, authenticated readiness, send, and reply collection; completed queries return immediately. Expired raw I/O retains lifecycle ownership until cleanup finishes; delayed connections cannot register handlers or send after timeout.
- Treat intent misses as provisional until query completion, allowing later fallback speech to recover. Freeze replies on completion or hard policy/query-timeout failures, preserve failed partial replies, and ignore subsequent events or write errors.
- Exercise both routed cascade and direct query replies, query correlation, blocked connection/write cleanup, invalid budgets, and deadline-capped settling with synthetic transport regressions.
- Apply the caller deadline to ask connection/send/reconnect/settling and event wait/listen connection/registration. Async ask/query/wait/listen cancellation removes handlers and retires owned work without closing another queued caller's session.
- Bound sync/async listener buffers with `max_buffered_events=256` by default; overflow raises `ThalovantRuntimeError` and retires the subscription. Keep transport predicate polling off the waiting caller thread.
- Align Ask's delayed fallback behavior: first speech starts a fixed 250ms settle window; first handled/soft miss without speech starts a fixed 5s empty-reply window. Windows are configurable on the client and clipped to the caller deadline; no empty success or post-hard-failure recovery is allowed.
- Retire listeners at their deadline even while the consumer is paused. Reconnect only during pre-publication preparation; never automatically replay a request after an application write starts.
- Return the first accepted nonblank runtime session ID from both Ask and Query, falling back to the requested session.

## 0.5.9

- Reject control-plane redirects before parsing a response or forwarding password-login bodies. Require HTTPS for credentials except explicit loopback HTTP used in local development; reject credentials embedded in API URLs.
- Suppress credential-bearing Requests exception chains and verify redirect rejection with real HTTP servers for bearer and password requests.

## 0.5.8

- Treat only `None` as the default connect/close budget; invalid explicit timeouts expire immediately before lifecycle changes. Disable persisted checkout credentials in CI.

- Make authenticated readiness part of one caller connection deadline. An unready session now raises `ThalovantConnectionError`; 0.5.7's extra best-effort settle allowance is removed.
- Return promptly on connect timeout or async connect cancellation while retaining ownership of unfinished connect/cleanup work. Replacement sessions wait within their own budget, concurrent connects share one admitted session, and late completion is retired before reconnect. Close also has a caller deadline; `wait_closed()` observes the actual retained cleanup.
- Include reconnect and send in each intent query deadline; a blocked optional fallback probe retains send/cleanup ownership until retired. Explicit failed fallback responses remain unknown.
- Preserve typed timeouts when Requests raises a socket/TLS timeout at the HTTPS handshake deadline, with admission cleanup before reconnect.
- Match policy denials to the querying request and reject intent descriptions carrying a different request ID, while preserving compatibility with ID-less replies.
- Add regressions for hung cleanup, late completion, concurrent connects, cancellation, and cross-request discovery events across the existing Python 3.10–3.14 CI matrix, plus a runtime dependency audit.

## 0.5.7

- `connect()` waits for the transport to admit the session it just built.
  It could return before `is_connected()` was true, and every operation runs
  through `_with_reconnect`, which calls `connect()` first: on that race the
  client closed a working session and dialled a second one. A hub that admits
  one session per identity refused the second, and the caller saw
  `HiveMind WSS handshake timed out` for a query that was never sent. The
  wait is bounded and quiet -- a predicate that never settles leaves the
  connection alone and lets the operation report the fault.
- `intents()` falls back to the engines' manifests when the hub never answers
  `ovos.intent.list`, not only when it refuses it. A connection allowed to
  publish the query still gets nothing from a runtime that does not implement
  it, and the caller cannot tell silence from refusal: both leave an empty
  listing, and the manifests answer either way. `source` says
  `engine-manifests` and `denied` names the query, as it already did for a
  refusal. `fallback=False` still raises, and so does a hub whose engines are
  silent too.

## 0.5.6

- Reject malformed Noise pin containers and values with `ThalovantConnectionError`, preserving the existing trust file.
- Preserve `ThalovantTimeoutError` when HTTPS Noise negotiation expires, after releasing the failed connection and admission.

## 0.5.5

- Implement HiveMind v3 Noise on HTTPS and MQTT using the published handshake primitives. HTTPS retains replica affinity and uses binary encrypted send/poll endpoints; MQTT carries raw Noise frames after admission. Both cipher suites and XXpsk2/KKpsk0 are supported.
- Verify HTTPS/WSS server certificates by default. Explicit `self_signed=True` on a transport remains available for intentionally configured development environments.
- Add `noise_state_dir` to the client and all transports. Preserve existing HiveMind identity/key paths by default; write private identity state atomically and retain server pins after authentication failures.
- Reset session keys and readiness on disconnect, reject unauthenticated application traffic, serialize chunked sends, and increase the default Noise handshake budget to 20 seconds.
- Add real TLS HTTP and threaded MQTT encrypted request/reply, large-message concurrency, reconnect, invalid-offer, wrong-password, pin and certificate regressions.

## 0.5.3

- `client.intents("en-us")` asks for one language again. A `str` satisfies the
  `Iterable[str]` hint, so a bare tag went through `list()` and became
  `["e", "n", "-", "u", "s"]`: the client sent five nonsense manifest queries
  and built an inventory from the answers to none of them. Both the sync and
  async methods take the same path.
- A fallback row whose `priority` is `NaN` or infinity no longer aborts intent
  discovery. Both are floats, and `int()` raises `ValueError` and
  `OverflowError` on them, so one malformed row took the whole inventory with
  it. The row is skipped and the rest are kept. A large but perfectly finite
  integer priority is kept too: `math.isfinite()` raises `OverflowError`
  converting one to a float, so guarding with it alone would have swapped one
  crash for another.
- Discovering fallbacks no longer costs the caller's whole timeout. An
  ovos-core without `ovos.skills.fallback.list` never answers it, and
  `inventory()` asks on every call, so each listing against an older hub waited
  out the full budget only to report the answer as unknowable. The probe now
  has its own short bound and is never longer than the caller asked for.

## 0.5.0

- **Breaking.** `ThalovantIdentity.crypto_key` is gone. Hubs stopped issuing a
  crypto key with HiveMind protocol v3, which derives its Noise pre-shared key
  from the client `password`, so the field named a credential that no longer
  exists. A `crypto_key` in an older identity file, config profile or API
  payload is still accepted and ignored, and both spellings stay in the
  bootstrap redaction set so an older stored payload carrying one cannot be
  logged. `create_client_identity` no longer mints one.
- **Breaking.** The WSS transport no longer installs a protocol subclass that
  short-circuits the pre-shared handshake. That override is what stopped this
  SDK reaching a HiveMind-core 5.x hub, which accepts only the v3 Noise
  handshake and closes anything else with `1008`; the bus client performs it
  from the identity password.
- The MQTT transport clears its session key, password handshake and handshake
  event at the start of each connection attempt. The key is now derived per
  connection from the password handshake rather than read from the identity, so
  carrying it into a reconnect encrypted the next hello with the previous
  session's key and the broker could not read it.
- **Breaking.** The HTTPS transport refuses a hub endpoint that is not
  `https://`. Removing the crypto key took the separate payload cipher with it,
  so TLS is the only confidentiality left on that hop, and the access key
  travels in the `authorization` query.
- `create_client_identity` drops `cryptoKey` and `crypto_key` from a
  caller-supplied `spec` rather than passing them through. The error redaction
  covers only what the SDK mints, so a legacy value left in by a caller could
  otherwise be echoed back inside an API error.
- The HTTPS transport no longer wraps outgoing messages in the crypto-key JSON
  envelope, and the MQTT transport no longer seeds its cipher from the identity.
  MQTT still derives a key from the password handshake where the hub offers one,
  and TLS protects both paths.
- `_runtime_crypto_key` is removed. It truncated an identity crypto key to the
  HiveMind runtime key size, and nothing derives a key from an identity field
  any more.

## 0.4.42

- Documentation: `ovos.intent.describe` is required only when the client has to ask for definitions separately. A runtime that honours `include_definitions` attaches them to `ovos.intent.list` and no describe is sent, so the permission is not needed at all there — which is about to be the common case. The previous wording said the permission was needed whenever `describe=True`. Reported by the Rust port's review.

## 0.4.41

- `ThalovantPolicyDeniedError.allowed` drops blank entries and trims the rest, alongside the non-string entries 0.4.40 already dropped. An empty string is no more a message type than `3` is, and printing one gives an operator a blank line among the types to allow. Settled with the .NET port, which had it right first.

## 0.4.40

- `list_intents` raises `ThalovantRuntimeError` when the hub answers `ovos.intent.list` with `ok: false`, instead of reading the missing `intents` key as an empty list. A refused listing is not an empty hub, and reporting it as no intents showed a person a device that can do nothing. `describe_intent` keeps returning an empty list for `ok: false`, which is a real answer: the hub does not know that registration. Reported by the Kotlin port's review.
- `ThalovantPolicyDeniedError.allowed` keeps only string entries. A number or a null in the hub's `allowed` list is not a message type, and stringifying one put `"3"` or `"None"` in front of an operator reading which types to allow. Reported by the Kotlin port's review.

## 0.4.39

- Keep partial results across describe batches. 0.4.38 sends describes in windows of 32, and a window that received no reply at all raised, discarding every earlier window's definitions. Windows are contiguous slices of the work, so a skill that stops answering can own a whole window: an unresponsive skill with more than 32 intents turned the entire inventory into a timeout, while the same skill with fewer intents only lost its sentences. A window with nothing now contributes nothing, and the call fails only when no window produced a definition — so a hub silent from the start still fails at the first window rather than after all of them. Reported by the Rust port's review.

## 0.4.38

- Send describes in batches of at most 32 (`intents.DESCRIBE_BATCH`), each batch its own subscription window, instead of putting every request in flight at once. A hub with 69 intents in two languages is 138 requests and, with every reply delivered twice, 276 inbound events; an SDK whose reply queue is bounded — the Rust port's bus channel holds 64 — dropped replies past its capacity and returned an inventory missing sentences. Reported by the Rust port's review. `describe_many(batch=0)` restores the old behaviour, and the per-batch deadline means a hub that answers nothing now fails after one batch rather than holding every request open.

## 0.4.37

- `HubIntentInventory.has_phrases` is true only when at least one intent carries at least one sentence; a manifest-path inventory whose describes all came back empty no longer reads as having phrases. Ports (Node, Swift, .NET) had already chosen this reading; the reference now matches them.
- `intents(languages)` trims each tag and drops a repeat of a language already asked for under another spelling (`en-us`, `en-US`, `en_us` are one language), so the hub is asked once per language. Reported by the Node port's review.
- An intent registered under both engines in one language keeps the template row's sentences; the keyword row, which carries none, no longer overwrites them. On the names-only fallback the first engine to name an intent decides its `engine`, as on the manifest path. Both reported by the Go port's review.

## 0.4.36

- Add the intent inventory: `ThalovantClient.intents(languages)` reads the hub runtime's intent manifest (OVOS-INTENT-4 §10) over the client's own session and returns a `HubIntentInventory` — every intent each skill registered, per language, with the sentences a person says to reach it as the skill's locale files wrote them, `{slot}` placeholders included. No control-plane credential is involved. `list_intents(lang)` and `describe_intent(skill_id, intent_name, lang)` expose the two underlying queries (`ovos.intent.list` / `ovos.intent.describe`); `AsyncThalovantClient` mirrors all three; the CLI gains `thalovant intents`.
- Queries are correlated by `context.request_id` like every other request, and a reply delivered more than once is taken once. Describes are sent together and matched by request id, or by the definition's own `skill_id`/`intent_name`/`lang` for a hub that does not echo the id.
- Add `ThalovantPolicyDeniedError` (a `ThalovantRuntimeError`), raised at once from the hub's `hive.policy.denied` with `denied_type`, `code`, `reason` and the `allowed` list, instead of waiting for a timeout. `intents(fallback=True)`, the default, falls back to the engines' own manifests (`intent.service.adapt.manifest.get` / `intent.service.padatious.manifest.get`) when `ovos.intent.list` is refused; the result then carries names only and `source="engine-manifests"`.
- A runtime that attaches each row's `definition` to `ovos.intent.list` when asked with `include_definitions` is used as such; one that does not is described row by row.

## 0.8.7 — 2026-09-26

Security hardening, plus a HiveMind MQTT data-plane topic migration. The security fixes below change no wire-protocol or identity-file behavior: API request bodies, `as_dict(include_secrets=True)`, and identity-file round-trips still carry the real secret values.

- **BREAKING**: migrate the HiveMind MQTT data-plane to the live topic scheme. The client now derives its three channels by appending a suffix to the credential's `topic_prefix` (the full plaintext base, including the client segment): publish requests to `<topic_prefix>/in`, subscribe for replies on `<topic_prefix>/out`, and retained presence / LWT on `<topic_prefix>/status`. This replaces the dead `c2s`/`s2c` derivation, including the access-key/`hub_id` topic construction and the optional SHA-256 topic hashing. `mqtt_topics_for_identity` now requires a non-empty `topic_prefix` and raises `ThalovantConnectionError` otherwise; it also normalizes the prefix before deriving the three channels — stripping surrounding whitespace and `/` characters, so a configured `/prefix/` yields `prefix/in` rather than `//in` — and rejects any prefix containing an MQTT wildcard (`#` or `+`) or a control character (`ord(c) < 0x20`, including NUL) with a `ThalovantConnectionError`. `MqttTopicSet` renames its `c2s`/`s2c` fields to `inbound`/`outbound` (`status` unchanged). `MqttBrokerCredentials` is trimmed to `{endpoint, username, password, topic_prefix, qos, tls}`; the `hub_id`, `c2s_topic`, `s2c_topic`, `status_topic`, and `hash_topics` fields — with their JSON/env parsing and serialization — are removed.
- **BREAKING**: remove the `admin` parameter (and the `owner_id` parameter it gated) from `ThalovantControlPlane.get_analytics_overview`, along with the `GET /v1/admin/analytics/overview` branch. This SDK serves non-admin Thalovant customers, for whom the admin route can only answer HTTP 403. The method now always calls `GET /v1/analytics/overview`; calls passing `admin=` or `owner_id=` now raise `TypeError`.
- Redact the `client` resource in `BootstrapIdentityResult.as_dict()` (the default `include_secrets=False`). The raw `POST /v1/clients` response carries every credential twice — the echoed request `spec` (`apiKey`/`password`/`cryptoKey`) and the `initial_identify` block plus `initial_identify_token` — and was returned unredacted, so the "safe" default output leaked the full identity. The default now deep-drops those keys (references such as `apiKeyRef` are kept); `as_dict(include_secrets=True)` still returns everything unchanged, including the raw client resource.
- Hide secret material from `repr()`/`str()` of `ThalovantIdentity` (`access_key`, `password`, `crypto_key`), `MqttBrokerCredentials` (username, password, and the topic fields, which can embed the access key), and `BootstrapIdentityResult` (the raw `client` response). Serialization is unaffected.
- Stop `HubDataPlaneEndpoints.from_mapping` from stringifying an `mqtt` credentials block into the endpoint map. An identity carrying `mqtt` credentials without an explicit `data_plane_endpoints` key leaked the broker username and password through the **default** `identity.as_dict()` and through `repr()`. The endpoint map now takes only the broker URL, so `identity.endpoint_for("mqtt")` returns that URL instead of a stringified credentials dict.
- Strip URL query strings from transport error text before it is stored in `ThalovantConnectionInfo.last_error` / `ThalovantHealth.last_error` or embedded in raised connection errors. Connection failures embed the request URL, whose query carries the data-plane access key (`?authorization=base64(<userAgent>:<accessKey>)`), and `thalovant health` printed it. `Transport.last_error()` still returns the raw exception object. This also covers the response-derived errors *raised* to the caller — `HiveMindHTTPTransport.connect()`, `_raise_for_emit_response()`, and the `doctor()` check detail — not just the stored `last_error`.
- Redact URL userinfo from an MQTT broker `endpoint` in the default (`include_secrets=False`) `MqttBrokerCredentials.as_dict()` and in `repr()`, and from `HubDataPlaneEndpoints` `repr()`. An endpoint of the form `mqtts://user:pass@host` previously showed its `user:pass@` credentials through the default, log-safe serializer and through `repr()`; `include_secrets=True` still returns the full endpoint for the wire and persistence paths.
- Redact secret-keyed entries (`password`, `token`, `api_key`, …) from the free-form `identity.metadata` map in the default `as_dict()` and keep `metadata` out of `repr()`. The map's keys are caller/API-controlled, so a secret-named entry could otherwise leak through the log-safe default; `as_dict(include_secrets=True)` returns metadata verbatim.
- Bound control-plane error messages. `ThalovantAPIError` messages for HTTP error responses no longer include the raw response body — which can echo the request back (for `POST /v1/clients` the request carries freshly generated credentials) and is attacker-sized — and instead carry the HTTP status plus a newline-collapsed server `detail`/`message`/`error` string truncated to 200 characters.
- README: state that `result.as_dict()` (the default) is safe to log and that `result.as_dict(include_secrets=True)` must never be logged. The old note implied the default path was already safe, which it was not before this release.

- Stop a closed WSS bus client from reconnecting forever. A failed `connect()` — or a `close()`/`disconnect()` while the underlying `ovos_bus_client` was in its reconnect backoff — left its `run_forever` thread reconnecting indefinitely, and once the hub was reachable each orphan re-completed HELLO/HANDSHAKE on the same access key and stayed connected for the process life. `_shutdown_wss_client` now sets a `thalovant_closed` flag that suppresses the reconnect (`on_error` no longer sleeps-and-reconnects, and `create_client` raises `WebSocketException` to end the base retry loop), so a thread already asleep in the backoff also stops (#26).

- Wake a WSS bus client's `run_forever` thread when the transport closes it after a hung handshake. When a hub accepts the socket and never completes the WebSocket handshake, the thread blocks in the handshake `recv()`; `close()` closes the file descriptor but does not wake a thread already blocked in `recv()`, so each such failed `connect()` parked one thread and one socket for the process life. `_shutdown_wss_client` now `shutdown(SHUT_RDWR)`s the raw socket before `close()`, which wakes the blocked read (#28, follow-up to #26).

## 0.4.26

- Correct the provisioning contract documentation. 0.4.25 was the reference implementation for six ports, and each port re-verified it against the API; the corrections below were confirmed against the API source before being written here. No runtime logic or method signature changes; the user-agent version advances to 0.4.26.
- `get_hub_runtime_capabilities` does not simply answer HTTP 409 when no client is connected. It first falls back to the hub's runtime-group snapshot (desired skills merged with the last observed inventory) and returns HTTP 200 with `source` set to `ovos-runtime-unavailable` or `ovos-runtime-timeout`, which marks the data stale; only `ovos-runtime` is a live reading. HTTP 409 is answered only when there is no snapshot at all — no runtime group, or a group with no desired and no observed skills. Callers must branch on `source` rather than treating any 200 as live. The route is also rate limited: HTTP 429 carries `Retry-After`.
- Document the marketplace and inventory `source` vocabularies separately, since they differ. A default (non-refreshing) `list_runtime_group_marketplace` returns `runtime-group-cache`, `runtime-group-cache-empty` (unique to that route), or `ovos-runtime-operator`; `ovos-runtime-operator-pending` appears there only with `refresh_inventory=True`, and is otherwise an inventory-route value. `list_runtime_group_inventory` never returns `runtime-group-cache-empty`.
- Note that the marketplace route's `data` is catalog-driven — the catalog unioned with the group's desired and observed skills — so it stays populated when nothing is reporting. Its `source` describes only the observation, so an empty-sounding `source` must not be read as an empty `data`.
- `install_runtime_group_skill` returns HTTP 200, not 201; the route upserts, so a repeat install updates the entry in place.
- `source_type` on skill install is a free-form string of 1–32 characters, not an enum of `catalog` and `git`. Only those two values are interpreted specially; any other value is stripped, lower-cased, and stored in that normalized form.
- Skill install has two distinct HTTP 402s: the plan-level API gate (`API access requires a paid plan.`) and a per-skill marketplace check (`This skill requires paid marketplace access for the tenant plan.`) on catalog entries whose `access_tier` is `paid`. A paid plan clears the first and can still fail the second.
- Document that `name`, `namespace`, and `domain` are immutable on `PATCH /v1/hubs/{id}`: a changed value fails with HTTP 400, while a value equal to the stored one is accepted and dropped. `update_hub` deliberately does **not** reject them client-side (some ports do) — the SDK cannot know the stored values without a second read, and refusing them outright would reject patches the API accepts. Patch only the fields you mean to change.
- Document that the `etag` for `update_hub` and `delete_hub` comes only from the `etag` **body** field of the hub resource. The API emits no `ETag` response header, so a prior `get_hub` is mandatory and there is nothing to read off the response headers.
- Document that the scope gate precedes the plan gate, which changes what a free-tier user actually sees: free-plan API tokens can only be minted with `hubs:read`, `clients:read`, and `clients:write`, so they can never carry `hubs:write` and therefore never see the HTTP 402 at all — every provisioning call fails with HTTP 403 `Insufficient scopes`. The 402 is reachable only from a dashboard session token or from a token minted on a paid plan and kept after a downgrade. `hubs:read` implies `hubs:inspect`, so the inspection reads do work on a free-plan token.
- Document that `list_runtime_groups`' `owner_id` is enforced (HTTP 403 `Ownership required` for a non-admin passing another tenant's id), unlike `list_marketplace_skills`, whose `owner_id` is silently overridden.
- Document that a hub's `spec` requires a non-empty `version` string (HTTP 422 otherwise) and fix the README's `create_hub` example, which omitted it and could not have succeeded as written.

## 0.4.25

- Add hub provisioning to `ThalovantControlPlane`. The hub surface was read-only, so the `hubs:write` scope the dashboard sells ("Create and update your hubs") had no SDK method that could use it. New: `create_hub`, `update_hub`, `delete_hub`, `release_hub`, `set_hub_rating`, `clear_hub_rating`, and `get_hub_runtime_capabilities`.
- Add runtime group and skill management: `list_runtime_groups`, `get_runtime_group`, `create_runtime_group`, `update_runtime_group`, `get_runtime_group_config`, `update_runtime_group_config`, `release_runtime_group`, `delete_runtime_group`, `install_runtime_group_skill`, and `uninstall_runtime_group_skill`.
- Honor the API's optimistic locking on the hub write routes. `update_hub` and `delete_hub` take a required `etag` keyword and send it as `If-Match`; the API rejects a stale or missing value with HTTP 412 and changes nothing. Runtime group routes do not use `If-Match`. `create_hub` sends an `Idempotency-Key` header, generated unless you pass `idempotency_key`. Retain the key before the first call and reuse it on every retry; omitting it generates a different key per invocation and can create another hub.
- Document the gates these routes sit behind. Everything except the rating, config-read, list/get, and runtime-capabilities methods needs a paid plan and a `hubs:write` token; the ratings need `hubs:write` only; `get_hub_runtime_capabilities` needs `hubs:inspect`; the runtime group reads need `hubs:read`. Both gates surface as the usual `ThalovantAPIError` (HTTP 402 `API access requires a paid plan.`, HTTP 403 `Insufficient scopes`).
- Add skill discovery, which closes the gap left by shipping `install_runtime_group_skill` with no way to learn what is installable. New: `list_marketplace_skills` (`GET /v1/marketplace/skills`), `list_runtime_group_marketplace` (`GET /v1/runtime-groups/{id}/marketplace`), and `list_runtime_group_inventory` (`GET /v1/runtime-groups/{id}/inventory`).
- The discovery reads are deliberately not paid-gated, matching the API: the catalog needs only `hubs:read` and the two group-scoped reads only `hubs:inspect`, so a free-plan token can browse the marketplace and inspect a runtime group before upgrading. Only the install itself needs a paid plan.
- `list_runtime_group_marketplace` resolves the catalog against one group (desired state, observed state, and the `installable` / `purchase_required` plan verdict per entry), while `list_runtime_group_inventory` reports only what the group is observed running. Neither answers HTTP 409 when nothing is reporting, unlike `get_hub_runtime_capabilities`; the inventory route returns an empty list with a pending `source`.
- Add a hub-provisioning walkthrough to the README (runtime group, hub, discover, skill, release) plus a "Discover Skills" section, and document every new method in `docs/api-reference.md`.
- No existing method signature changed.

## 0.4.24

- Fix the stale data-plane user agent. `thalovant.client.DEFAULT_USERAGENT` was pinned at `ThalovantPythonSDK/0.4.19`, so the 0.4.20, 0.4.21, 0.4.22, and 0.4.23 releases all identified themselves as 0.4.19 to hubs. The control-plane user agent was correct but only because it was hand-maintained every release.
- Derive every user agent from a single source of truth. `thalovant/_version.py` now owns `__version__` and builds `USER_AGENT` from it; `client.DEFAULT_USERAGENT` and `control.DEFAULT_CONTROL_USER_AGENT` are both that value, and `thalovant.__version__` re-exports it, so no version literal can drift again. Public names and values are unchanged.
- Add `tests/test_version.py`, which pins each user agent to `__version__`, matches the package version against `pyproject.toml`, and rejects any hard-coded version literal in a user-agent string.
- Document `retry_after_seconds` on the `token_quota_exceeded` bullet in the README. Both API-token 429s carry it, but only `token_rate_limited` said so, which left callers of the quota error without the programmatic retry field.

## 0.4.23

- Document token auth for CI and automation in the README: pass a scoped API token as `ThalovantControlPlane(access_token=os.environ["THALOVANT_API_TOKEN"])` to skip the login call entirely. Tokens come from the dashboard's API Tokens page or from `login_with_browser()`, and are durable, scoped, and revocable. The SDK does not read the environment variable itself, so the example passes it explicitly.
- Document the two API-token 429 responses under Common Issues: `token_rate_limited` for the plan's per-minute request rate (60 per minute on the free plan) and `token_quota_exceeded` for the daily or monthly call quota, which names the `quota`, `limit`, and `used`. Both carry `Retry-After` and `retry_after_seconds`; the SDK does not retry either automatically.

## 0.4.22

- Add `ThalovantControlPlane.login_with_browser()`: RFC 8628-style browser device-flow sign-in for accounts without a password (for example Google sign-in). It prints a short user code and verification URL (or hands the authorization payload to a custom `prompt` callable), optionally opens the browser at `verification_uri_complete`, polls the token endpoint at the server-provided interval (adding five seconds on `slow_down`), and stores the resulting scoped API token on `access_token` exactly like `login()`. Denied and expired requests raise `ThalovantAPIError`; exceeding `timeout` raises `ThalovantTimeoutError`.

## 0.4.21

- Add the `OperationStatus` literal type (`requested`, `committed`, `applied`, `ready`, `failed`, `timed_out`) and use it for `OperationResource.status`; export it from the package root.
- Add optional `otp_code` and `recovery_code` parameters to `ThalovantControlPlane.login()` for MFA-enabled accounts; they are sent only when provided.
- Fix the documented `preferred_protocols` default in the API reference to the actual `("wss", "https", "mqtt")` order.

## 0.4.20

- Add `OperationResource` and `ThalovantControlPlane.get_operation()` for polling durable control-plane commands.
