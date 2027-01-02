# Suggestions: thalovant (Python SDK)

## End `run()` on a `ws://` link the SDK refuses

- **Problem:** `AsyncHubSession.run()` treats the refusal as a hub that cannot be reached and tries for ever, with the reason at DEBUG only (`AsyncHubSession._keep_up`, `src/thalovant/session.py`). Only the caller can change the answer.
- **Proposal:** raise it from `run()` at once, as for a changed hub key. `is_cleartext_refusal()` (`src/thalovant/_cleartext.py`) already tells it apart. As a new `LinkSupervisor` outcome it also needs a case in `contracts/conformance/link-keeping-vectors.json`, so all SDKs should do it together.
- **Impact:** low effort here, one vector for every SDK. A misconfigured device says why instead of staying silent.

## Refuse redirects on the WebSocket link

- **Problem:** aiohttp's `ws_connect` follows a redirect from `wss://` to `http://` (`AUDIT.md`, 2027-01-01).
- **Proposal:** on the SDK's own session, a `TraceConfig` whose `on_request_redirect` raises. A session the caller gives cannot be covered that way.
- **Impact:** low effort. A hub behind a redirecting proxy stops connecting, so it needs a changelog line.

## `connect()` and `ask()` on a link the hub is about to refuse

- **Problem:** after an XX handshake `connect()` returns before the hub has judged the client's key (`AsyncHiveMindTransport._attempt`, `src/thalovant/_hive.py`). Sends, `healthcheck()` and `doctor()` wait for the verdict; plain `connect()` does not, and `ask()` on a refused WebSocket link fails with "HiveMind transport stopped: ... closed (1008)" instead of `ThalovantClientKeyRejectedError`.
- **Proposal:** raise the session's verdict (`Link.verdict()`, `Link.settle(verdict)`) from `ask()` when the link stopped under it. Leave plain `connect()` alone or add `connect(confirmed=True)`: waiting in every connect makes each first-contact question 750 ms slower.
- **Impact:** low effort (the signal exists). `ask()` already fails, so this only makes the message useful.

## An acceptance frame from the hub

- **Problem:** a hub that accepts an XX handshake says nothing, so a client can only wait out 750 ms of silence, and a refusal is a bare close that proxies can strip of its code. Every SDK has to infer both.
- **Proposal:** propose to hivemind-core that the hub sends one authenticated frame as soon as it has accepted the handshake, and a refusal frame with a reason before it closes. The SDKs already treat any authenticated hub frame as acceptance, so the first half needs no client change.
- **Impact:** removes the 750 ms wait on first contact and the guessing. Needs an upstream change and a hub release; old hubs keep the window.

## Shared cases for a send on a refused link

- **Problem:** the `runtime` capability now says a fire-and-forget send must not return on a refused link, but only Python's own tests check it. `contracts/conformance/link-keeping-vectors.json` classifies closes; it has no case for "a frame was written, then the hub closed".
- **Proposal:** add cases to the link-keeping vectors as `{handshake, hub_frames_before_close, close_code, ms_after_handshake, expect: returned | client_key_rejected | hub_refused | connection_error}`, and have each SDK run them against its fake hub.
- **Impact:** medium. One more file for every consumer, and each needs a fake hub that reads before it closes (`docs/sent-means-accepted-porting.md`).

## Shared intercom vectors

- **Problem:** the `intercom` capability has no conformance vectors; each SDK proves it with its own loopback tests, so the text rule (NFC, 1-280, `<` `>`, control/bidi/format characters, lone surrogates), the do-not-disturb rule (valid IANA zone, `start != end`) and the problem-code to error-kind mapping can drift between five implementations that each use a different Unicode and timezone database.
- **Proposal:** a `intercom-vectors.json` of text, target, DND and repeat validation cases and the error-kind mapping, claimed by the capability.
- **Impact:** low effort; adds one file to every consumer's obligations.
- **Plan:** cases as `{call, args, expect: sent body | refusal}` for `announce_body`, `speaker_update_body` and the DND rule, plus `{status, body, expect: error kind}` for the mapping and one case that an intercom error carries no `input` or `ctx` (0.14.2); then one loader test per SDK. Timezone names: fix only names every database agrees on (`Europe/Paris` valid, `Mars/Phobos` refused), so the Rust SDK can keep its shape check.

## A `thalovant login` command with a credential store

- **Problem:** the CLI reads `THALOVANT_API_TOKEN` or `--token` (`src/thalovant/cli.py` `_control_plane_from_args`) and has no way to sign in. `interactive_login()` is the right engine for one, but the SDK has nowhere to keep the token. Printing it for the caller to export would put a credential on a terminal and in shell history.
- **Proposal:** `thalovant login [--browser | --device] [--scope ...]`, which keeps the token in the platform keychain (or a `0600` file under `~/.config/thalovant/`) with its `token_id`, and `thalovant logout`, which revokes it. Then have the `skills` commands read the stored token when neither variable nor option is given.
- **Impact:** medium. It needs an owner decision on where a CLI credential lives. It would also be the "combined CLI entry" the browser sign-in contract describes, which only the MCP server has today.

## A typed "browser sign-in unavailable" error

- **Problem:** `browser_login()` raises a plain `ThalovantAPIError` with status 404 when the API does not offer browser sign-in. A caller that wants its own fallback has to read `status_code`. `interactive_login()` already does that fallback.
- **Proposal:** a `ThalovantBrowserLoginUnavailable(ThalovantAPIError)` subclass, raised for the 404 and for an unusable configuration.
- **Impact:** low. The contract deliberately added no error types this round.


## Give `GET /v1/bridges` a cursor

- **Problem:** one answer holds at most 500 bridges and there is no cursor (`list_bridges`, `src/thalovant/control.py`).
- **Proposal:** add `cursor`/`next_cursor` to the API route, then an iterator in the SDK.
- **Impact:** low today (owners have a handful of bridges); matters for platform-wide admin tooling.

## Codes on the 412 and the deactivated-owner 403

- **Problem:** a stale `etag` and a deactivated owner's account answer without a `code`, unlike every other chat apps refusal.
- **Proposal:** `code: "etag_mismatch"` and `code: "account_deactivated"` in the API; the SDK needs no change to read them.
- **Impact:** callers could branch on `code` everywhere instead of on status and prose.

## A shared vector file for chat apps

- **Problem:** the `chat-apps` capability has no conformance vectors, so each port's parsing (unknown values, required members, `fields`) is checked only by its own tests.
- **Proposal:** add `contracts/conformance/chat-apps-vectors.json` (payload in, model or refusal out) and have each consumer run it.
- **Impact:** medium: makes drift between the five implementations visible in CI.

## Deduplicate questions by `request_id` on the hub

- Problem: a question written to a connection that dies before the reply is lost, because resending it could run a skill twice (`AsyncThalovantClient._ask_reserved` stops at `published`).
- Proposal: the hub remembers `(client key, request_id)` for a minute, drops a second copy and routes the first copy's reply to the connection the second arrived on. SDKs could then resend once, safely.
- Impact: covers the half-open Wi-Fi case, the largest one left. Needs hivemind-core work and a capability flag so SDKs only resend to hubs that do this.

## Abandon a dial that never returns

- Problem: `HubSession` runs one connection attempt at a time. A `connect` callable with no timeout of its own that never returns means no further attempt.
- Proposal: an optional ceiling on one attempt, after which its client is retired on arrival and a new attempt may start.
- Impact: low for the SDK's own clients, whose handshakes are bounded.

**Managed hub recovery.** Keep the late-answer and cancellation checks when changing request deadlines.
