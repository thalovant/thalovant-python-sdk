# Audit

Known issues, technical debt and security findings for `thalovant` (the Python SDK and the parity reference). Each entry cites the code and the test that show it. Line numbers are at `main` 51069339 (2026-11-03).

Test run behind this file: `python -m pytest -q` on Python 3.12, 1828 passed, 1 skipped (branch `feature/intercom-v1`, final-API round, 2026-11-11). `ruff`, `mypy` and `scripts/check-sdk-parity.py` also pass. (The 0.11.0 round before it: 1621 passed, 1 skipped.)

## 2026-12-24: fixed: `emit`, `utter`, `doctor` and `health` reported success on a link the hub refused

Test run behind this entry: `python -m pytest -q` on Python 3.12, 2014 passed, 1 skipped. `ruff check src tests scripts`, `mypy` (strict) and `scripts/check-sdk-parity.py` pass. No real hub was contacted: the refusal is reproduced with `FakeHub.key_refusal_code`, `key_refusal_reads` and `key_refusal_delay` (`tests/fake_hub.py`), which make the in-process hub read the client's frames and then close, as hivemind-core 5.3.17a1 does when a client's Noise key contradicts the pinned one.

- Cause: `NoiseClientProtocol._receive` (`src/thalovant/_noise_runtime.py`) is ready as soon as it has written the third XX message, and `AsyncHiveMindTransport._attempt` (`src/thalovant/_hive.py`) reports the link up at that point. The hub judges the client's key only after reading that message, and answers with silence or a close. `AsyncThalovantClient.emit` (`src/thalovant/client.py`) wrote its frame and returned; `_cmd_emit` and `_cmd_utter` (`src/thalovant/cli.py`) printed `sent`; the close arrived later and nothing read it. `healthcheck()` and `doctor()` read the same early state: `thalovant doctor` printed `connect: ok - connected and handshake completed`, and `thalovant health` printed `ok` whenever the close had not arrived yet.
- Fix: `AsyncThalovantClient._publish` writes the frame, then `AsyncHiveMindTransport.settle` waits until the hub is known to hold the session (KK handshake, a frame from the hub, the link still up `REFUSAL_SETTLE_MS` after the handshake, or a carrier that answers each request) or the link closes. A refusal is raised as `ThalovantClientKeyRejectedError` or `ThalovantHubRefusedError`, any other close as `ThalovantConnectionError`. `healthcheck()` (`_health_once_settled`) and the `connect` check of `doctor()` wait the same way; `_cmd_health` prints `failed` with the refusal, and `health` and `doctor` open the connection themselves (`_CONNECTION_COMMANDS`).
- Found in review of the first version and fixed with it: a first dial that failed was cleaned up through `close()`, which `_publish` took for the caller hanging up, so the refusal of the second link was swallowed (`test_a_refusal_after_a_second_dial_is_still_raised`); `settle()` counted a timeout during a teardown as acceptance (`test_a_window_that_runs_out_during_a_teardown_is_not_acceptance`); `--json emit` printed a second, contradictory object when closing failed after `{"sent": true}` (`test_cli_json_keeps_one_result_when_closing_fails`).
- Found in a second review, by the agent, and fixed with it: the window's timer believed a link that was only still marked connected, so after a program had held the event loop past the window a close that had been on the socket all along was passed over and the send returned (`_window_closing`, `_READER_TURN_MS`; `test_a_held_up_event_loop_does_not_turn_a_refusal_into_sent`); a redial or a disconnect that began as the close arrived turned the typed refusal into a generic error, and `healthcheck()` then returned a snapshot instead of raising (the verdict is now kept with its session, `AsyncHiveMindTransport._verdict`; `test_a_refusal_keeps_its_name_when_the_link_is_torn_down_under_the_wait`); a caller's `close()` crossing the hub's refusal made the send return as if sent (`test_closing_the_client_does_not_hide_a_refusal_the_hub_already_sent`); a later send whose dial never started was given the refusal of the session before (`test_a_dial_that_never_started_is_not_given_the_last_sessions_refusal`).
- Tests: `tests/test_sent_means_the_hub_has_it.py` (64). Against `main` 60 fail; the four that pass are the happy paths (`sent` three times, and `health` and `doctor` saying `ok`).

Still open after this change:

- **`connect()` returns normally on a WebSocket link the hub is about to refuse.** The sends, `healthcheck()` and `doctor()` wait for the verdict; plain `connect()` does not. See `SUGGESTIONS.md`.
- **`ask()` on a refused WebSocket link raises `ThalovantConnectionError("HiveMind transport stopped: HiveMind WSS connection closed (1008).")`**, not the typed refusal. It fails, so nothing is reported as done, but the message does not name the key folder. `intents()` and `HubSession` do raise the typed error.
- **MQTT and a custom `transport=`**: `SyncLink.settle` and `SyncLink.refusal` (`src/thalovant/_link.py`) know nothing, so a send, a health check and the doctor there report as before.
- **A link opened with KK counts as accepted at once** (`_begin_settling`): the hub's answer proved it holds this client's pinned key. A hub that closes such a link right after, for another reason, is not seen by the send that was just written; the next call finds the link down.
- **A write that itself fails as the hub closes** ("HiveMind WSS send failed") reports the write failure, not the refusal: `_fail_live` ends the session locally before the reader has read the hub's close. Nothing is reported as sent.
- **An event loop held up twice in a row** (past the window, and again for the 20 ms that follow) can still pass over a close that was waiting. Async client only; the sync client and the CLI run their own loop.
- **A refusal later than 750 ms after the handshake** is read as an ordinary drop, by this change and by the link-keeping contract it follows.
- **A refusal is inferred, not stated.** hivemind-core closes with 1008 for a refused key and for other policy reasons, and some proxies drop the code. Any 1000, 1005 or 1008 close in the window after XX is reported as a rejected key. That rule predates this change (`refusal_after_handshake`, `src/thalovant/_hive.py`).
- **`--json health` names the refusal's class in `error`; `--json doctor` does not.** `ThalovantDoctorCheck` has no field for it, so the class is only in the check's `detail` text.
- **`thalovant --json emit` prints no JSON for arguments the command line refuses (exit 2) or for an interrupt (exit 130).** Documented in `docs/cli.md`.
- **Cost**: the first send, `healthcheck()` or `doctor()` on a WebSocket link just opened with XX returns 750 ms after the handshake when the hub stays silent (`emit` measured 751 ms against 0.1 ms before, `healthcheck()` 751 ms against 0.0 ms, median of 15, in-process hub). A paired link, an established link and HTTPS polling are unchanged (0.1 ms).
- **`describe_many()` sends through `emit()`** (`src/thalovant/intents.py`), so called first on a new XX link its first query waits for the hub's first frame, at most the same 750 ms. `client.intents()` lists first, so the hub has spoken by then. Read from the code, not measured.

## 2026-12-15: known trade-off, slashless special-scheme text loses what precedes `@`

Redaction runs on every string a hub or client map holds, so plain text that starts like a slashless special-scheme URL, such as `https:meet me @ 5pm` or `file:notes@2026.txt`, is shortened (`https: 5pm`, `file:2026.txt`). A URL reader treats those values as userinfo plus host, so they are cut on purpose: leaking a password costs more than a mangled note. Raised by CodeRabbit on the Go and Rust pull requests; not changed.

## 2026-12-15: fixed: `https:user:pw@host` kept `user:pw@` in redacted output

- `_redact_credentials` (`src/thalovant/protocols.py`) needed at least one slash or backslash after the scheme, so `https:user:pw@host` (read as `https://user:pw@host` by URL parsers) kept its password in `as_dict()` and in `repr(ThalovantIdentity)`. A special scheme now needs none.
- Test: `tests/test_identity.py::test_redact_credentials_handles_single_slash_and_backslash_forms`.

## 2026-12-15: fixed (private report): `repr(ThalovantIdentity)` printed `user:password@` from `default_master`

- `ThalovantIdentity` (`src/thalovant/identity.py`) marked only `access_key`, `password` and `metadata` `repr=False`; `default_master` was printed as written, so `print(identity)` or `log.debug("%r", identity)` leaked a password embedded in the hub URL while the docstring said `repr()` hides secrets. `as_dict()` already redacted it. Now `__repr__` redacts it.
- `_redact_credentials` (`src/thalovant/protocols.py`) left `https:/user:pw@host` and `https:\\user:pw@host` untouched (`urlsplit` finds no authority in them). It strips them now.
- Tests: `tests/test_identity.py::test_identity_repr_hides_userinfo_of_default_master`, `::test_redact_credentials_handles_single_slash_and_backslash_forms`.
- Fixed 2026-12-15: the default port is 5679 in every SDK when an identity file has no `default_port` (Rust was 443), and every SDK reads `default_port`, `defaultPort`, `port` and `hub_http_port` (Python lacked `defaultPort`, Rust lacked `hub_http_port`). The sign-in flow writes `default_port: 443` explicitly, so real hubs are unaffected. Reported by Akrem Ziani ([@akremziani](https://github.com/akremziani)).

## 2026-12-14: fixed (CodeRabbit, PR 124): `_redact_credentials` rebuilt the host; README "safe to log"

- `_redact_credentials` (`src/thalovant/protocols.py`) rebuilt the authority from `hostname` and `port`: `https://user:pw@[::1]:8443/hive` lost its brackets, a port that is no number (`:bad`, `:99999`) raised `ValueError` from `as_dict()` (and so from `doctor()`), and `https://user:pw@:8443` has no hostname, so the password stayed. It now cuts only the userinfo out of the network location; a value `urlsplit` refuses loses everything between `//` and the `@`. The MQTT endpoint and `ThalovantIdentity.default_master` both go through it.
- `README.md` called `as_dict()` safe to log; it keeps query strings and fragments as written, so a credential in a query stays. The README now says so.
- Test: `tests/test_control.py::test_redacted_default_master_keeps_the_host_as_written` (six cases).

## 2026-12-14: fixed (CodeRabbit, PR 122 follow-up): userinfo left in `as_dict()`; overstated docstring; FAQ disclosure

- `ThalovantIdentity.as_dict()` (`src/thalovant/identity.py`) kept `default_master` whole without secrets, so a hub URL with `user:password@` reached `BootstrapIdentityResult.as_dict()`, which the README calls safe to log. It now goes through `_redact_credentials`, as the MQTT endpoint does.
- `_without_url_userinfo` (`src/thalovant/control.py`) skipped strings without `://`, so `//user:password@host/x` in `client` kept its credentials. It now handles network-path references.
- The `_drop_echoes` docstring said the error could not keep the text even if the API echoed it elsewhere; it removes members, not text, and now says so (as the CHANGELOG, FAQ and intercom guide already did).
- `FAQ.md` said to read `ApiToken.ai_disclosure` after any sign-in; `login_with_browser()` and `interactive_login()` return a dictionary (`result.get("ai_disclosure")`).
- Test: `tests/test_control.py::test_bootstrap_default_as_dict_strips_scheme_less_and_default_master_userinfo`.

## 2026-12-14: intercom error privacy, `detail` from `message`, `fields` vectors, URL userinfo, callback port (0.14.2)

Test run behind this entry: `python -m pytest -q` on Python 3.12, 1895 passed, 1 skipped, 1 failed: `tests/test_ask_windows.py::test_ask_first_speech_needs_no_handled_and_later_fragments_do_not_extend_window`, an 80 ms settle window, with the machine at load 45; it and `tests/test_blocking_guard.py` passed 3 of 3 alone. `ruff`, `mypy --strict` and `scripts/check-sdk-parity.py` pass.

- **Fixed: an intercom error kept the body's `input` and `ctx`** (security review L5). `_api_error(response, without_echoes=...)` and `_drop_echoes` (`src/thalovant/control.py`), applied by `AsyncThalovantControlPlane._request_with_headers` to every path `_is_intercom_path` names. Tests: `tests/test_intercom.py::test_an_intercom_error_keeps_no_input_and_no_ctx`, `::test_an_intercom_error_inside_a_detail_object_keeps_no_input_either`, `::test_every_intercom_route_drops_the_echo`, `::test_an_error_on_any_other_route_still_keeps_the_whole_body`; the first three fail with the scrub switched off.
- **Fixed: `ThalovantAPIUnreachableError` kept the transport's exception as `__context__`.** `_AiohttpSender.send` and `_BlockingSender._send_blocking` raised `_unreachable(error) from None` inside the `except` block: `from None` hides the original from a printed traceback but keeps it on `__context__`, and a requests exception holds the request (URL, headers, body: an announcement's text) on `.request`. Both now raise after the handler. Test: `tests/test_intercom.py::test_an_unreachable_api_keeps_no_request_on_the_error` (both senders).
- **Fixed: `detail` was `None` for the intercom refusals**, whose sentence is in `message`: `_problem_fields` (`src/thalovant/errors.py`) falls back to it. Tests: `tests/test_api_error_vectors.py` (shared vectors) and `::test_a_message_is_the_detail_only_when_there_is_no_detail_sentence`.
- **Fixed: `BootstrapIdentityResult.as_dict()` passed `hub` and `selected_endpoint` through** with any `user:pass@` in a URL, where the six other SDKs strip it: `_without_url_userinfo` (`src/thalovant/control.py`) now strips it from every URL string in `hub`, `client` and `selected_endpoint` unless `include_secrets=True`. Test: `tests/test_control.py::test_bootstrap_result_default_as_dict_strips_url_userinfo`.
- **Fixed: `NativeSignIn.code_from` did not compare the port** (`src/thalovant/native_auth.py`, `_port_of`), unlike the Node SDK's `sameTarget()`; the Rust SDK's `same_target` had the same gap and is fixed in the same round. Test: `tests/test_native_auth.py::test_a_callback_that_reached_another_port_is_refused`.
- **Found while adding the shared `fields` cases:** the Rust SDK read a nested `detail.fields` when the top-level list named nothing, where this SDK keeps the top list (`_problem_field_names`). The vectors now fix this SDK's rule ("a fields list at the top wins over the one inside detail, even when it names nothing").

## Open: known limitations

### Intercom: the timezone and Unicode checks use this machine's databases

`_timezone()` (`src/thalovant/intercom.py`) asks `zoneinfo`, so a name is valid when this machine's tz database knows it; the API asks its own (case-sensitive on Linux). Where no database exists (Windows without the `tzdata` package) only the shape is checked and the API decides (`tests/test_intercom.py::test_the_zone_shape_is_the_fallback_only_where_there_is_no_timezone_database`). `announcement_text()` uses `unicodedata`, whose version follows the Python build: a character assigned in a newer Unicode than the SDK's (or the API's) can pass here and be refused there, or the reverse. The API's answer stays authoritative; the 422 is the fallback.

### Fixed in the review round 2 (PR 114)

- **A requests-style session blocked the event loop** (and so the `announce(wait=True)` deadline): `_BlockingSender.send` (`src/thalovant/control.py`) now reads on a worker thread (`tests/test_intercom.py::test_the_wait_deadline_bounds_a_stalled_read_through_a_requests_style_session`, `::test_a_requests_style_session_is_read_off_the_event_loop_thread`). A cancelled read is abandoned, not interrupted: the thread ends with the session's own `timeout`.
- **A 403 carrying `urgent_scope_required` and the generic "Insufficient scopes" sentence was a plain `ThalovantAuthError`**, and a top-level `null` hid the nested `announcement_id`, `matched`, `not_speakers`: `_error_kind` and `_problem_member` fixed (`tests/test_intercom.py::test_the_urgent_scope_code_wins_over_the_generic_insufficient_scopes_refusal`, `::test_a_top_level_null_or_wrong_type_does_not_hide_the_member_inside_detail`).
- **Docs claimed `wait=True` needs `intercom:read` as well, and that cancel is owner/admin only**: both were wrong against the API (`app/auth/utils.py:232`, `app/routes/intercom.py` `cancel_announcement`); corrected in the guide, README, docstrings and porting notes.

### Fixed in this round (final API)

- **Rooms, groups and the key length** (was L6): `IntercomTargets.as_dict()` caps every list at 50 names of 64 characters and `idempotency_key()` caps the key at 128 printable ASCII characters (`tests/test_intercom.py::test_a_target_list_holds_at_most_50_names_of_at_most_64_characters`, `::test_an_idempotency_key_is_at_most_128_printable_ascii_characters`).
- **A replayed announcement is marked** (`Announcement.replayed`, from `Idempotency-Replayed: true`; `::test_a_replayed_announcement_says_so_and_a_first_answer_does_not`, `::test_a_replayed_sending_announcement_is_202_and_stays_replayed_after_wait`).
- **The text rule is the API's** (was: 1-280 and control characters only): `<` `>`, format characters, bidi controls, lone surrogates, private use and separators are refused first (`::test_a_text_the_api_would_refuse_is_refused_first_and_never_echoed`).
- **Quiet hours** that are on need a real IANA zone and `start != end`; unknown `dnd` keys are refused (`::test_an_unusable_do_not_disturb_is_refused_before_anything_is_sent`).

### Intercom: a poll that fails after the POST leaves an accepted announcement

`AsyncThalovantControlPlane.announce(wait=True)` (`src/thalovant/control.py`) sends the POST, then polls `get_announcement` (`intercom:read`, which `intercom:send` implies: `app/auth/utils.py` `expand_granted_scopes`). A 429 or a network error fails a poll after the announcement was accepted, and the exception carries no announcement id (`tests/test_intercom.py::test_a_failed_poll_surfaces_after_the_post_was_accepted`). The callers' answer is a fresh `idempotency_key`: calling again with the same key replays the stored announcement (with its id) and does not send again. Not fixed in the SDK because an exception cannot also return the accepted announcement; the docs say so (`docs/guides/intercom.md`).

### Intercom: the announcement text is held in memory and in the request body

`announce_body()` (`src/thalovant/intercom.py`) builds the request body, which holds the text, and `AsyncThalovantControlPlane.announce()` (`src/thalovant/control.py`) sends it. Nothing in the SDK logs or raises it, and `Announcement` never carries it (`tests/test_intercom.py::test_announce_normal_sends_the_contract_body_and_reads_deliveries`). An intercom error keeps no `input` or `ctx` member of the body (0.14.2), but a server that put the text in another member, or in `detail` or `message`, would still reach `problem`; the contract says the API never does. Also unverified against a live API: the announcement-list shape (`items` and `next_cursor`) is read from the contract's description, with `data` and `cursor` accepted as well.

### A blocking handler on MQTT or a custom transport holds up that transport's receive worker

- **What:** WSS and HTTPS are native asyncio transports. A synchronous handler on them is posted to the client's own FIFO `CallbackThread` (`src/thalovant/_hive.py` `_call`, lines 409-419; `src/thalovant/_loop.py` `CallbackThread` 219 and `OffLoop` 259). The receive loop never runs user code. MQTT (`HiveMindMQTTTransport`) and a caller's own `transport=` go through `SyncLink`, which hands a synchronous handler to the transport "as it is" (`src/thalovant/_link.py` lines 15-16). `_ConnectionLifecycle._deliver_binary` (`src/thalovant/transport.py` 327) and the bus and hive dispatch beside it then call it inline on the MQTT `_receive_loop` worker (955).
- **Effect:** On MQTT, a handler that blocks delays every later frame. Paho keeps queueing frames meanwhile. Once 256 frames are waiting (`transport.py` 581/700), `_on_message` (939) fails the session.
- **Docs:** The sync client's `on_hive()` and `on_binary()` docstrings (`src/thalovant/client.py` 2671, 2692) say the handler "runs on this client's handler thread". That holds on WSS and HTTPS. On MQTT the handler runs on the transport's receive worker. Both docstrings correctly say a blocking handler holds up the next frame.
- **Status:** This is a design decision. Moving MQTT onto the callback thread would change the reference AST digest that every consumer SDK acknowledges, so it belongs in a coordinated release. The decision came from CodeRabbit's thread on #81 (`transport.py`, "Dispatch binary subscribers outside transport receive loops"), which is now resolved, so the limitation is recorded here.
- **Covered by:** `tests/test_wss_end_to_end.py::test_a_sync_handler_runs_off_the_loop_and_may_call_the_client_mid_turn` asserts that a WSS handler runs on `thalovant-handlers`.

## Closed in this sweep

- **The parity gate stopped on a consumer acceptance of the wrong shape (2026-11-08, CodeRabbit on #86).** `scripts/check-sdk-parity.py` `validate_consumer` and `compare_conformance` read a consumer's manifest and each capability entry with `.get`. A `null`, list, string or number there raised `AttributeError`, which `check()` does not catch, so a whole-workspace run ended in a traceback and the consumers after the malformed one went unchecked. A string `reference_digests` was searched as text, so one that merely contained the current digest passed. `acceptance_entries()` now checks those shapes, and that every evidence path and hash is a string, and raises the gate's usual `ValueError`. `file_hash()` checks its argument's type before `root / name`, which raised `TypeError` for a number or a list. `tests/test_sdk_parity_contract.py::test_an_acceptance_entry_that_is_not_an_object_is_a_controlled_error`, `::test_an_acceptance_field_of_the_wrong_shape_is_a_controlled_error`, `::test_an_acceptance_of_the_wrong_shape_is_a_controlled_error` `::test_one_malformed_consumer_does_not_stop_the_workspace_run` and `::test_evidence_that_is_not_a_path_is_a_controlled_error` fail without it. The other item without an answer, `listed_in` in `HubIntentInventory.as_dict()` (#90), was already fixed in f8688da (#105).

- **Review-body items on #38, #53, #59 and #60 (2026-11-03).** All four were fixed before their PRs merged, and each is covered by a test listed in [MAINTENANCE_REPORT.md](MAINTENANCE_REPORT.md). One test did not pin the fix it covered. `test_create_client_identity_drops_a_callers_legacy_crypto_key` checked only `cryptoKey` and `crypto_key`, so reverting the normalized match in `control.py` 1906-1910 to two exact `pop`s passed. It now also sends `Crypto-Key`, `CRYPTO_KEY` and `cryptokey`. No open issue came out of these items.

- **Review-body items on #19, #44 and #78 (2026-11-03).** Five of the six were already fixed and are covered by tests, which are listed in [MAINTENANCE_REPORT.md](MAINTENANCE_REPORT.md). The sixth is a type narrowing in a test helper: `tests/test_control.py` `_bootstrap_mqtt_result` read `result.identity.mqtt.password` without checking that `mqtt` is set, and it now asserts that first. No open issue came out of these items.

- **The alias cap per conversation had no test.** `_remember_conversation` caps a group at `MAX_CONVERSATION_ALIASES` (`client.py` 372 and 1705, from 22d0551 / #84). Nothing failed when the cap was removed. `tests/test_conversation_continuity.py::test_one_conversation_keeps_a_bounded_number_of_aliases` now fails without it, with a 33-name group against a cap of 8.
- **The late carry under the id the reply returned had no test.** The late `ovos.utterance.handled` callback also files the carried session under the id `ask()` returned (`client.py` 1993-1998 and 2196-2201, from 22d0551 / #84). The existing late-handled test continued under the request's own id, so this path was never exercised. `test_a_late_handled_event_files_the_carry_under_the_id_the_reply_returned` now fails without the fix: the follow-up `ask(session_id=reply.session_id)` sends no `converse_handlers`.

## Browser sign-in (0.11.0)

Read at branch `feat/browser-sign-in` (from `main` 44b6e2b). Behind it: the full suite, 224 browser sign-in tests (`tests/test_browser_login_vectors.py` and `tests/test_browser_login.py`), and 14 hand mutations of the new code, 13 of them killed. The fourteenth replaced the token answer's shape check with `_accept_token({})`, which raises the same error with no status, so it is equivalent.

- **Another user on the same computer can sign the program in as themselves.** The authorization URL reaches the browser as a process argument (`_present_browser_login` and `_open_browser_quietly`, `src/thalovant/control.py` 4344-4370, through `webbrowser.open`). On a shared machine, another local user can read it from the process table. They can open it in their own browser and approve it with their own account, and the redirect lands on the same `127.0.0.1` port with the right `state`. The program is then signed in to *their* account. This is RFC 8252's loopback flow as `gh auth login` and `aws sso login` run it: the state and the challenge sit in the URL, so neither helps here. A forwarded callback port (`ssh -L`, a port-forwarding tool) has the same effect across machines: whoever's browser reaches the forwarded port completes the sign-in. The docs therefore promise only that a link sent to somebody on another computer delivers nothing to the sender. The consent page's `device_name` is what the approver sees. No mitigation in the SDK. A single-user desktop, the case this flow is for, is unaffected.
- **Deny reaches the SDK only once the dashboard sends it.** The SDK raises `ThalovantDeviceLoginDenied` on `error=access_denied` (`classify_request`, `_loopback.py` 91). The consent page sends that only after the dashboard change in the same train. Until then, a Deny never calls back and the sign-in expires after `timeout` (300 s).
- **`can_open_browser()` does not prove a browser exists.** It reads `CI`, `SSH_*`, `DISPLAY` and `WAYLAND_DISPLAY` (`src/thalovant/native_auth.py` 200), as the contract says. A Linux desktop with a display but no `xdg-open` still chooses the browser. The printed URL is the fallback there: once the browser is meant to open, the sign-in does not turn into a device login.
- **Windows and macOS were not run.** This branch ran only on Linux (Python 3.10, 3.12 and 3.14), and CI runs `ubuntu-latest` only. The Windows exclusive-address option (`_loopback.py` 185) is `pragma: no cover`, and macOS's `open` is reached only through `webbrowser`.
- **`ai_disclosure` is still dropped by `ApiToken`.** It stays in the raw token answer that `browser_login()` returns. See [SUGGESTIONS.md](SUGGESTIONS.md).
- **Fixed in review (CodeRabbit on #113):**
  - **The token endpoint, or any path, could leave the API.** `/https://collector.example/token` passed the configuration check, and `_send`'s `lstrip("/")` plus `urljoin` made it a foreign URL. A colon or a broken percent-escape anywhere in `token_endpoint` now makes the configuration unusable (`_usable_token_endpoint`, `native_auth.py`). `_send` refuses every request whose resolved origin is not the API's (`tests/test_browser_login.py::test_no_request_leaves_the_api_origin`). The Node port found the request-layer half.
  - **An `authorization_endpoint` no browser can open was usable.** Port 0 and a host that is not a real hostname or IP address (`https://%/authorize`) are now refused (`_real_host`, `native_auth.py`). These came from the Node and .NET ports.
  - **A callback's `error` could carry the state into a message.** Only RFC 6749's codes are kept (`OAUTH_ERRORS`, `_loopback.py`).
  - **A message cut to 200 characters could keep part of a secret that redaction then missed.** The answer is now redacted before the message is built (`_redacted_response`).
  - **A transport error kept the request body in `__context__`.** `_without_secrets` now always builds a new error, and it is raised outside its handler, so it has no cause and no context.
  - **A `HEAD` answer had a body.** It now carries headers only.
  - **The accepted tab could report failure after 60 s** for an exchange that then succeeded. The tab now waits for the end; `close()` bounds it.
  - **`device_name=""` sent the hostname.** Only `None` gets the default now.
  - **An early answer could end in a TCP reset.** The listener closed with bytes still unread: the rest of an oversized head, or a POST body behind a 404. macOS then loses the answer; Linux shows `ECONNRESET` from a 200 KB head. `_answer` (`_loopback.py`) now drains first (`tests/test_browser_login.py::test_an_early_answer_is_not_lost_to_a_reset`). Found by the Rust port.

  Each fix has a test in `tests/test_browser_login.py` or a case in `browser-login-vectors.json`, and each was checked by reverting it: 10 of 10 reverts failed a test.

## Chat apps (0.10.0)

- **`GET /v1/bridges` has no cursor.** `list_bridges()` returns at most 500 bridges (`MAX_BRIDGE_LIST_LIMIT` in `src/thalovant/control.py`); a platform admin listing every bridge cannot page past that. `tests/test_chat_apps.py::test_list_bridges_refuses_a_blank_filter_and_a_bad_limit_before_sending` pins the bound.
- **The routes' 412 and the deactivated-owner 403 carry no `code`.** A stale `etag` answers `detail: "ETag mismatch"` only (`test_a_stale_etag_is_the_apis_412`), so callers branch on `status_code`.
- **No zeroing of credentials.** `SecretValue` (`src/thalovant/chat_apps.py`) keeps the credential as a Python `str` until it is garbage collected; Python cannot wipe one. It only guarantees that nothing prints it (`test_a_secret_never_prints`).
- **Kotlin, Swift and .NET do not cover chat apps.** Recorded as not applicable in `contracts/sdk-parity.json` because the API's impact records name no obligation for them; a port would need that decision first.
- **The language-matching reference moved upstream.** `ovos-spec-tools` 1.17.0a1 (2026-11-03) matches `yue` to `zh-HK`; `closest_lang` here returns `None` for it, so `tests/test_language_matching.py::test_matching_agrees_with_ovos_spec_tools_over_a_sweep` failed with `('yue', ['fr-CA', 'zh-HK', 'zh-cmn'])`. The `dev` extra now caps it below 1.17 (`pyproject.toml`). Adopting the new match is a coordinated parity change to the `listing` vectors in every SDK, not a test fix. Re-measured on 2026-12-14 with 1.20.0a1 (Dependabot #123): 11 of the shared vector cases differ (`en` among `en-US`/`en-GB` gives `en-GB`; `en` among `en-US`/`en` gives `en`; `fil` among `tl`/`fil` gives `fil`; `yue`, `und-Arab` and `und-CH` give `None`), and the sweep fails first on `('ar', ['und-Arab'])`. `.github/dependabot.yml` now ignores ovos-spec-tools 1.17 and later, so the cap stays until that parity change.

## 2026-12-17: questions over a dropped link

- Fixed: a question asked while the link was briefly down, or whose socket closed before the first byte, was lost (`tests/test_question_over_a_dropped_link.py`).
- Known limit: a question written to a socket that then dies, including a half-open one that accepts the bytes, is still lost. The SDK cannot tell whether the hub has it, and the hub does not deduplicate by `request_id`. See SUGGESTIONS.md.

## 2026-12-17: a redial that hangs

- Fixed: `HubSession` and `AsyncHubSession` held their lock for the length of a connection attempt, so a hub that accepted and said nothing blocked later questions and `close()` (`tests/test_redial_does_not_block.py`).
- Open: a `connect` callable that never returns still occupies the single dial for good. Questions and `close()` return, but no new attempt starts.

**Managed hub recovery.** The recovery path accepts only a matching request ID with the explicit interim flag. It never sends a second command.
