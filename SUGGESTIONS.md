# Suggestions: thalovant (Python SDK)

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
