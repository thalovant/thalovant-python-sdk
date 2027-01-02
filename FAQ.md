# FAQ: thalovant (Python SDK)

**Why is my `ws://` hub refused?**
Because the access key is in the WebSocket URL, and `ws://` sends it unencrypted. Only a hub on this computer (`localhost`, `127.0.0.0/8`, `::1`) is exempt; a hub on your own network is not. Use `wss://`. If the hub has its own certificate, pass `ca_file="/path/to/ca.pem"`. If you trust the network and accept that the key can be read on it, pass `allow_cleartext=True` (`--allow-cleartext` on the command line). The error is `ThalovantCleartextRefusedError`, and nothing retries it: `AsyncHubSession.run()` ends with it. The rule: `docs/cleartext-and-tls.md`. Code: `src/thalovant/_cleartext.py`; tests: `tests/test_cleartext_and_tls.py`.

**Does a session I pass in follow redirects with my access key?**
No, not on a request the SDK sends. The hub link (WebSocket and HTTPS polling) and the API clients ask for no redirect on each request, on an `aiohttp.ClientSession` or a `requests.Session` of yours as on the SDK's own, and a 3xx answer is an error: `ThalovantConnectionError` "answered with a redirect" for the WebSocket, "redirected the request" for polling, `ThalovantAPIError` "redirects are disabled" for the API. Your session is not changed, so your own requests on it follow redirects as before. Caveat: for the WebSocket this uses `ClientSession._ws_connect`, which aiohttp does not document; it was checked on aiohttp 3.11.0 and 3.14.5. An object that is not an `aiohttp.ClientSession` is used as it is. Details: `docs/cleartext-and-tls.md`.

**`thalovant emit` printed `sent`. Did the hub act on it?**
Not necessarily. `sent` (and `emit()`, `send_utterance()`, `reply()`, `send_action()`, `send_code()`, `propagate()`, `escalate()`, `broadcast()` returning) means the message was written to the link and the hub holds the session: it accepted this client's key and password. It does not mean a skill handled the message, or that the hub's policy let this connection publish that type; a hub drops or denies those without closing. A refusal that arrives more than 750 ms after the handshake is not seen either. Over MQTT, and with a `transport=` of your own, there is no close to read, so `sent` means only "written". Use `ask()` when the answer matters. Implemented in `AsyncThalovantClient._publish` (`src/thalovant/client.py`) and `AsyncHiveMindTransport.settle` (`src/thalovant/_hive.py`); tested in `tests/test_sent_means_the_hub_has_it.py`. One exception: if you call `close()` while the call is still waiting, it returns at once without the hub's confirmation.

**Why does `emit` or `utter` fail with "The hub refused this client's Noise key"?**
The hub pins the first Noise key a connection shows it and refuses any other. The key lives in a `hivemind` folder beside the identity file (`noise_state_dir` names another one), so an identity file copied without that folder gets a new key, and the hub closes the link as soon as it sees it. Until 0.14.8 `emit` and `utter` returned as if the message had gone out, and the CLI printed `sent`. Now they raise `ThalovantClientKeyRejectedError`; the CLI prints it on stderr and exits 1 (`--json`: `{"sent": false, "error": "ThalovantClientKeyRejectedError", ...}`). Copy the key folder along with the identity file, point `noise_state_dir` at the folder that holds the key the hub trusts, or pair again.

**`thalovant doctor` or `thalovant health` says the hub refused this client's Noise key. What now?**
The hub pinned another key for this identity; see the question above for the two ways out. Both commands wait for the hub's verdict before they say `ok`, so `failed` with this reason is the hub's answer, not a network fault. `client.healthcheck()` raises `ThalovantClientKeyRejectedError` for it, and `client.doctor()` fails its `connect` check.

**Why is the first `emit` on a new connection slower than the next ones?**
Only with a key the hub has not seen on a WebSocket (an XX handshake: first contact, or after the key or the pin was lost). There the hub answers a key it accepts with silence and one it refuses by closing, so the first send waits until 750 ms have passed since the handshake, or until the hub sends anything. The message is written before the wait. Later connections use KK, whose answer is the hub's verdict, and add nothing; neither does HTTPS polling, where the hub answers every request.

**Why is there no `intercom()` method, and is intercom a safety system?**
The HiveMind mesh already has an `intercom` frame (hub-routed messages between clients), so the HTTP calls are `announce`, `get_announcement`, `list_announcements` and `*_intercom_*`. Intercom is announce-only text spoken by each speaker's own TTS; it is **not a certified safety system** and does not replace smoke or CO alarms, medical alert devices or emergency services. The API does not store the text (a keyed hash and the length only), and intercom does not record or store speech; while an alert sounds it only checks whether a reply is an acknowledgement.

**Why did `announce(wait=True)` raise after the announcement was accepted?**
`wait=True` polls `get_announcement` (`intercom:read`, which `intercom:send` implies); a poll can still fail on a 429 or the network. The announcement exists and the exception has no id. Create a fresh `idempotency_key` (`str(uuid4())`) **before** the first call and keep that exact key (a new key is a different attempt and can announce twice), then call again with it and `wait=False`: the POST replays the stored announcement, with its id, makes no status read and does not say it twice (with `wait=True` the repeat call polls again and can raise the same error). If the first call had no key, nothing can replay it: find the announcement with `list_announcements(hub, limit=5)` (newest first) before sending again.

**Why did my second announcement say nothing, and the result is the first one?**
The same `idempotency_key` replays the stored announcement (`Idempotency-Replayed: true`) for 24 hours and never sends again, whatever its status. You reused a key (or a constant like `"dinner"`). Use a fresh `str(uuid4())` per announcement you mean to send; to send the same text again on purpose, use a new key.

**`announce` raised `ThalovantHubUnreachableError`. Can I send again with the same key?**
Not to send again: a replayed `failed` announcement stays `failed`. The hub may have spoken it, and a `failed` record is not proof that it did not. Read `get_announcement(hub, error.announcement_id)`, weigh the risk of saying it twice, and use a new key only when you choose to send a second attempt.

**How do I stop an urgent announcement that is repeating?**
`cancel_announcement(hub_id, announcement_id)` (`intercom:send`): status `cancelled`, `hub_confirmed=False` when the hub could not confirm. Only while `sending`, else `ThalovantNotCancellableError` (409). Other controls: the hub's switch, the platform kill switch, a speaker's `receive`, and somebody acknowledging by voice.

**Why does `announce` wait longer than my client's `timeout`?**
The API waits up to 10 seconds for the hub, so `announce` never uses a request timeout under 25 s (`INTERCOM_ANNOUNCE_MIN_TIMEOUT`); a longer client `timeout` is kept.

**Why is `get_announcement(hub, "..")` a `ValueError`?**
An id that is `.`, `..`, empty, or holds `/`, `?`, `#`, a backslash or a control character is refused before any request: a dot segment would change the route.

**Can an intercom error show the text I announced?**
Not through `input` or `ctx`. The error of every intercom call (`announce`, settings, speakers, announcements, cancel) drops every `input` and `ctx` member of the API's error body, at any depth, before `problem`, `detail` and the message are made (`src/thalovant/control.py` `_drop_echoes`), and an API out of reach raises `ThalovantAPIUnreachableError` with no cause or context that could hold the request. The SDK removes members, not text: if the API wrote the text into `detail` or `message`, it would stay. The API leaves the text out of its intercom errors.

**Why is `error.detail` set now for `urgent_scope_required` and the other intercom refusals?**
Since 0.14.2 `detail` reads the problem's `message` when it has no `detail` sentence (at the top, then inside a `detail` object). The intercom refusals put their sentence there; before, `detail` was `None` for them.

**How long should I wait after a 429?**
`error.retry_after_seconds`: the body's `retry_after_seconds`, else the `Retry-After` header, else `RateLimit-Reset`. `None` when the API named no wait. `wait_for_operation` rides out a 429 for that long (never past its `timeout`); a 429 on a poll of `announce(wait=True)` is raised, as any failed poll is.

**Where is the AI disclosure after a device login?**
`poll_device_login()` returns an `ApiToken`: read `token.ai_disclosure` (since 0.14.2), the English text the API sends with a token, shown to the person at first contact; `None` from an API that does not send it. `login_with_browser()` and `interactive_login()` return the token answer as a dictionary: read `result.get("ai_disclosure")`, absent from an API that does not send it. `GET /v1/legal/versions` has every language.

**Why does an urgent `announce` raise `ThalovantUrgentScopeRequiredError`?**
`priority="urgent"` (and so every `repeat`) needs the scope `intercom:urgent` in addition to `intercom:send`. Nothing implies it. Nothing was spent: no rate token, no hub call. Sign in again with the scope (a paid plan), or send a normal announcement.

**Why is a Home Assistant link in the speaker list but `receive=True` fails with `ThalovantNotASpeakerError`?**
A connection that cannot play speech (`can_play` false: `home_assistant`, `developer` and `embedded` unless its owner declared `spec.intercom.can_play: true` on the connection) is listed so it can be greyed out, but it cannot receive and is never part of `all`, a room or a group.

**What does `announcement.replayed` mean?**
The API answered with `Idempotency-Replayed: true`: this is the stored announcement for your key, nothing new was sent, whatever its status. Do not tell the person it was sent anew.

**Why does everything raise `ThalovantIntercomPlatformDisabledError`?**
Intercom ships dark: until the platform operator turns it on, `get_intercom_settings` reads `unavailable_reason="platform"` for every hub and every write and announcement is a 503 `intercom_disabled_platform`. Reads and `cancel_announcement` still work.

**Why was nobody spoken to?**
A speaker is skipped unless its `receive` is true (`skipped_not_receiving`, even for urgent), a normal announcement is skipped inside quiet hours (`skipped_dnd`; urgent bypasses them), and an offline speaker is `offline`. `ThalovantIntercomDisabledError` is the hub's switch being off only when the error is exactly that class: `ThalovantIntercomPlatformDisabledError` and `ThalovantIntercomUnavailableError` (a kid or public hub) are kinds of it, so check them first before telling anybody to change the hub's setting. `delivered` is not "heard": there is no playback receipt.

**How do I sign in without a password?**
`api.interactive_login()`. On a machine with a browser it opens the Thalovant consent page and waits for the browser to come back to `127.0.0.1` (browser sign-in, `browser_login()`). Elsewhere it prints a device code to approve from any browser (`login_with_browser()`).

**Why did `interactive_login()` print a code instead of opening my browser?**
One of these holds: `CI`, `SSH_CONNECTION` or `SSH_TTY` is set; you are on Linux with neither `DISPLAY` nor `WAYLAND_DISPLAY`; or the API answered `GET /v1/auth/native/config` with a 404 (an API without browser sign-in) or something unusable. `thalovant.native_auth.can_open_browser()` tells you the first part. `interactive_login(method="browser")` forces the browser.

**The browser did not open. What now?**
Open the address the SDK printed (`Opening your browser to sign in to Thalovant. If it does not open, visit:`) in a browser on the same computer. The sign-in waits 300 seconds (`timeout=`).

**Can I approve a browser sign-in from my phone?**
No. That is the point of it: the browser that approves delivers the code to its own computer's `127.0.0.1`. To approve from another device, use `interactive_login(method="device")`.

**What does "This answer does not belong to the sign-in in progress." mean in a tab?**
That tab came back with another sign-in's `state`, for example an old attempt. The sign-in in progress keeps waiting for its own tab.

**Does a browser sign-in token behave like a device login token?**
Yes. Both are API tokens that last 365 days, are listed in the dashboard and count against the plan. Each sets `access_token` and `token_id`, and `revoke_api_token()` revokes either one the same way.

**Why do I get `invalid_grant` after approving?**
The code was not exchanged within 60 seconds, or it was already used. Codes are single-use, and presenting one twice revokes the token it minted. Start the sign-in again; never retry the exchange.


**How do I connect a Telegram bot to a hub?**
`api.create_bridge(hub_id, "telegram", token=SecretValue(token))`, then `api.list_bridge_chats(bridge.id)` and `api.update_bridge(bridge.id, allowed=[...])`. The first non-empty `allowed` starts the bridge. See `docs/guides/chat-apps.md`.

**Why does `create_bridge` raise `ThalovantPlanError`?**
The owner's plan has no room: Free plans allow no chat apps, and paid plans allow `max_chat_bridges`. Read `api.get_bridge_networks(hub_id).allowance` first.

**How do I pause or resume a chat app?**
`api.update_bridge(bridge_id, paused=True)` or `paused=False`. A `plan_limit` hold lifts on its own once the plan has room again; resuming it yourself works only then (otherwise `ThalovantPlanError`).

**Which credentials does each connector need?**
`api.list_chat_app_connectors()` lists them by key (`connector.secrets`): Telegram, Discord and Mattermost take `token`; Matrix `access_token`; Twitch `refresh_token` and `client_secret`. Non-secret settings (a Matrix `homeserver`, a Twitch `bot_login` and `client_id`) follow `connector.config_schema`.

**Can a credential end up in my logs?**
Not through the SDK: wrap it in `SecretValue`, which prints `<redacted>` and cannot be pickled. The API never returns a credential; `bridge.secrets_set` lists only the keys.

**What does `status.reason == "TokenRejected"` mean?**
The network refused the bridge's credentials. Replace them with `replace_bridge_token()` or `replace_bridge_secrets()`.

**Why did my settings change fail with `bridge_url_not_public`?**
An address setting (a Matrix homeserver, a Mattermost URL) must be a public `https://` host on port 443. `error.fields` names the setting.

**Why does `list_bridge_chats` answer `bridge_running` on Telegram?**
Telegram lets only one reader fetch updates. Pause the bridge, wait a minute, then list the chats.

## What happens when the computer sleeps or changes network?

`AsyncHubSession.run()` replaces the link. It looks every 2 seconds for a new network or a sleep of more than 20 seconds, waits for the calls under way to end, then connects again; that last part takes as long as the hub and the network need. Measured with a hub on the same computer: a new link 0.76 seconds after a 25-second freeze. `HubSession` has no loop of its own and still finds out when its ping goes unanswered, about 30 seconds later. Implemented in `src/thalovant/_moves.py` and `AsyncHubSession._run_watching`; tested in `tests/test_moves.py`.

## Does `ask()` retry when the connection to the hub drops?

It waits and sends, it does not resend. A question asked while a link that was up is down waits up to six seconds (never past `timeout`) for the link, then goes out. Once any of it has been written to the socket it is never sent again, because nothing says whether the hub already has it: that `ask()` raises, and whether to ask again is the person's call. Implemented in `AsyncThalovantClient._ask_reserved`, `HubSession.ask` and `AsyncHubSession.ask`; tested in `tests/test_question_over_a_dropped_link.py`. A session and its client share the six seconds (`tests/test_question_deadlines.py`).

### What does `timeout` cover?

All of it, when you pass one: waiting for another call on the same `HubSession`, waiting for another message on the connection, connecting, sending and collecting the reply. A question whose time runs out before its first byte is not sent. The connection stays open when the question was only waiting for another message to go out; an attempt to connect that takes too long is given up. One exception: when a `HubSession` question fails after it was sent, the dead connection is closed before the error reaches you, which can take up to 8 seconds more.

### What happens to a question while a reconnect hangs?

It fails within its own `timeout` (six seconds when the link had been up and the reconnect was already under way) and is not sent. `HubSession.close()` and `AsyncHubSession.close()` do not wait for the reconnect.

**Managed hub recovery.** By default, `ask()` waits 12 seconds. If a managed hub confirms it queued this question during recovery, the client allows up to 45 extra seconds once, without resending. A silent hub gets no extra time. Set `timeout` for a fixed deadline.
