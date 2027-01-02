# Maintenance Report

## 2027-01-02: a session the caller passes in follows no redirect either

Why: 0.14.12 refuses a redirect of the WebSocket request on the SDK's own session only. An `aiohttp.ClientSession` the caller passed in followed it, with the access key in the URL, and the docs told the caller how to stop that. The owner asked for the SDK to do it.

Changed: `src/thalovant/_hive.py`. `_WSSCarrier._dial` opens the socket on a caller's session through `_open_websocket`, which runs aiohttp's `ClientSession._ws_connect` on a stand-in (`_RedirectsOff`) that adds `allow_redirects=False` to the request; a 3xx answer to the upgrade is the same "answered with a redirect" error on either session. Tests: `tests/test_redirects_on_a_callers_session.py` (38), one renamed in `tests/test_cleartext_and_tls.py`. Docs: `docs/cleartext-and-tls.md` (the "stop it yourself" trace is gone), CHANGELOG, AUDIT, FAQ, QUICK_FACTS, SUGGESTIONS. The parity reference moves to `8fffb9096b07`.

Not changed: the SDK's own session (its trace), HTTPS polling and the API clients, which already asked for no redirect on every request and are only tested here with a caller's session. The caller's session object is not touched. No version bump: the release workflow makes it.

Caveats:

- The refusal uses `ClientSession._ws_connect`, which aiohttp does not document. It was run on aiohttp 3.11.0 and 3.14.5 only.
- An object that is not an `aiohttp.ClientSession` is used through its own `ws_connect`.
- The eight consumers have not recorded the new reference digest, so a release stops at its parity gate until they do.
- `docs.thalovant.com` was not updated.

Verification: `python -m pytest` on a cluster test pod, Python 3.13.18 with aiohttp 3.14.5, two workers: 2284 passed, 1 skipped. With aiohttp 3.11.0, six files (`test_redirects_on_a_callers_session.py`, `test_cleartext_and_tls.py`, `test_control_security.py`, `test_wss_end_to_end.py`, `test_sdk_parity_contract.py`, `test_dependency_floor.py`): 243 passed, 1 skipped. `ruff check src tests scripts`, `mypy` (strict) and `scripts/check-sdk-parity.py` pass there. **Not run: Python 3.10 to 3.12 and 3.14, the build and `twine check`, the parity check against the eight consumers, and GitHub Actions (switched off).**

Transparency Report: AI model Claude Fable 5.2 (Claude Code). Actions: wrote the fix, its tests and this entry; read the seven other SDKs for the same gap. Oversight: written at the owner's request, reviewed through the pull request.

## 2027-01-01: a redirect of the WebSocket request is not followed

Why: the URL of that request holds the access key. aiohttp followed a redirect from `wss://` to `http://` or to another host, and no other SDK does.

Changed: `_refusing_redirects` and the WSS connect error in `src/thalovant/_hive.py`. Docs: `docs/cleartext-and-tls.md`, CHANGELOG (also the other fixes of this day), AUDIT, SUGGESTIONS, and the digest row in QUICK_FACTS. The parity reference follows. Tests: three in `tests/test_cleartext_and_tls.py`.

Not changed: retries, and HTTPS polling, which already refused redirects.

Caveat: a session the caller supplies still follows redirects over WebSocket; the docs show how to stop it.

Verification: the changed Python files parse, and `scripts/check-sdk-parity.py` accepts the reference. The redirect path was read in aiohttp 3.11.0, 3.13.5 and 3.14.5. **Not run: the test suite, `ruff`, `mypy` and the builds**, by whoever wrote this.

Transparency Report: AI model Claude Opus 5.6 (Claude Code). Actions: wrote the fix, its tests and this entry. Oversight: written at the owner's request, reviewed through the pull request.

## 2027-01-01: `ca_file` no longer needs the default certificates

With `ca_file` or `self_signed=True`, the SDK's own session still read the default store first, so an empty or broken `REQUESTS_CA_BUNDLE` stopped a link that does not use it; now the SDK loads only the store in use (`src/thalovant/_hive.py`, `_aiohttp.py`; review of pull request 144). Tests added and the parity reference refreshed; **the test suite, `ruff`, `mypy` and the builds were not run** by whoever wrote this. Transparency Report: AI model Claude Opus 5.6 (Claude Code), fix, tests and this entry, at the owner's request, reviewed through the pull request.

## 2027-01-01: a `ws://` link to this computer never uses a proxy

Why: `ws://` to loopback is allowed because the access key does not leave the machine. With `HTTP_PROXY` or `ALL_PROXY` set and no `NO_PROXY`, it was dialled through the proxy, which received the key in the clear.

Changed: `proxy_for` (`src/thalovant/_aiohttp.py`) names no proxy for a `ws://` or `http://` URL to loopback, by the same test as the refusal. Docs: `docs/cleartext-and-tls.md`, `AUDIT.md`. The parity reference follows. Tests: four in `tests/test_cleartext_and_tls.py`.

Not changed: `wss://`, `https://`, and `ws://` to another host with `allow_cleartext=True`. HTTPS polling was not affected: it never dials `http://`.

Caveats: a session the caller supplies keeps its own proxy. The control plane uses the same function, so an API at `http://localhost` is now reached directly too.

Verification: the changed Python files parse, and `scripts/check-sdk-parity.py` accepts the reference. **Not run: the test suite, `ruff`, `mypy` and the builds**, by whoever wrote this.

Transparency Report: AI model Claude Opus 5.6 (Claude Code). Actions: wrote the fix, its tests and this entry. Oversight: written at the owner's request, reviewed through the pull request.

## 2027-01-01: an empty `ca_file` is refused

Why: `ca_file=""`, for example from an empty environment variable, loaded the system's authorities without a word, though the option promises that only the given one is trusted (review of pull request 144).

Changed: `checked_ca_file` in `src/thalovant/_aiohttp.py` raises `ValueError` for an empty or blank value when a client or a transport is made. `--ca-file ""` was ignored and is now refused too (`src/thalovant/cli.py`). `docs/cleartext-and-tls.md` and the parity reference follow. Test: `test_an_empty_ca_file_is_refused_before_any_trust_store_is_read`.

Verification: the changed Python files parse, and `scripts/check-sdk-parity.py` accepts the reference. **Not run: the test suite, `ruff`, `mypy` and the builds**, by whoever wrote this; the checks of the pull request are the first run.

Transparency Report: AI model Claude Opus 5.6 (Claude Code). Actions: wrote the fix, its test and this entry. Oversight: written at the owner's request, reviewed through the pull request.

## 2027-01-01: a refused `ws://` link ends the session loops

Why: `AsyncHubSession.run()` and the background dials of `HubSession` retried the refusal for ever, though only the caller can change it. The .NET, Swift and Node SDKs already stop, and Python is the reference.

Changed: `ThalovantCleartextRefusedError` (new, public, with `host`) in `src/thalovant/errors.py`; `session.py`, `client.py`, `_question.py`, `_cleartext.py`, `cli.py` (`thalovant health` names it). The message shows an IPv6 host without brackets. `contracts/sdk-parity.json`: the reference moves again. Docs: `docs/cleartext-and-tls.md`, CLI, FAQ, QUICK_FACTS, CHANGELOG, AUDIT, SUGGESTIONS.

Not changed: every other retry, `LinkSupervisor`, and the link-keeping vectors.

Caveat: `HubSession` has no loop to raise from. It logs the refusal once and stays quiet until something is called on it.

Verification: every changed Python file parses, and `scripts/check-sdk-parity.py` accepts the reference. **Not run: the test suite, `ruff`, `mypy`, the package build and the docs build.** The new tests have never run; run the whole suite before merging.

Transparency Report: AI models Claude Fable 5.2 and Claude Opus 5.6 (Claude Code). Actions: wrote the change, its tests and these entries. Oversight: written at the owner's request, reviewed through the pull request.

## 2027-01-01: `ws://` beyond this computer is refused; a private CA can be trusted

Why: the WebSocket URL carries the hub access key, and `ws://` was accepted for any host, so anyone on the path could read it. `self_signed=True` switched certificate checks off without a word, and was the only option in the code for a hub with its own CA (security review of 2027-01-01).

Changed: `src/thalovant/_cleartext.py` (new: the rule and its message), `_hive.py`, `_aiohttp.py`, `_question.py`, `client.py`, `transport.py`, `cli.py`. New keyword arguments `allow_cleartext=False` and `ca_file=None`, and `--allow-cleartext` and `--ca-file`. `self_signed=True` logs one warning for each connection. `contracts/sdk-parity.json`: the reference moves, so every consumer has to record it. Docs: `docs/cleartext-and-tls.md` (the rule for all SDKs), API reference, protocols, CLI, README, FAQ, QUICK_FACTS, CHANGELOG, AUDIT, SUGGESTIONS.

Caveats: a hub reached over `ws://` on a local network stops connecting until the caller opts in or moves to `wss://`. Redirects were left open here and closed the same day (above).

Not changed: `wss://`, HTTPS polling and MQTT without the new options. MQTT already refused a broker without TLS.

Verification: every changed Python file parses, and `scripts/check-sdk-parity.py` accepts the reference. **Not run: the test suite, `ruff`, `mypy`, the package build and the docs build.** Nothing was tried against a real hub. The new tests have never run; run the whole suite before merging.

Transparency Report: AI models Claude Fable 5.2 and Claude Opus 5.6 (Claude Code). Actions: wrote the change, its tests and these entries. Oversight: written at the owner's request, reviewed through the pull request.

## 2027-01-01: the job that can publish installs nothing

Why: the publish job installed the test dependencies (packages of OpenVoiceOS and HiveMind, open version ranges) and ran the tests while holding the PyPI identity and a write token. Those projects' credentials were taken on 2026-12-31; one bad release of theirs could have published `thalovant` under our name (security review of 2027-01-01, finding 2).

Changed: `.github/workflows/publish.yml` is three jobs: `test` (installs, tests, read-only), `build` (`python -m build` with the build tool alone, files handed on as an artifact, then the SBOM), `publish` (environment `pypi`: takes the artifact, attests, uploads, verifies, attaches; no checkout, no install). `.github/workflows/auto-release.yml`: the workflow token is read-only by default; `test` installs and tests, `release` only creates the GitHub release and starts the publish run. `AUDIT.md`.

Not changed: what is built, the attestations, the trusted publisher on PyPI (same workflow file and environment), the approval before `publish`.

Verification: both workflows parse and their embedded scripts compile (checked on a cluster pod); the publish job holds no checkout and no install step. Not run: Actions is off here since 2026-12-31. The first release is the real test.

Transparency Report: AI model Claude Fable 5.2 (Claude Code). Actions: split the two workflows, wrote the entries. Oversight: the owner asked on 2027-01-01 whether the SDKs are sound; pull request review.

## 2027-01-01: the version commit is pushed by an app; main takes pull requests only

Why: since 2027-01-01 every default branch of the organisation refuses a direct push (rule "pull request required", after the intruder's pushes of 2026-12-31). Auto Release pushed its version commit to `main` with the workflow token, so every release would have stopped at that push.

Changed: `.github/workflows/auto-release.yml`, job `plan`. The commit is made as before and pushed with a GitHub App token (`actions/create-github-app-token`, pinned to a commit). The app's client id and key are the variable `VERSION_COMMIT_APP_CLIENT_ID` and the secret `VERSION_COMMIT_APP_PRIVATE_KEY` of the new environment `release-commit`, which hands them to runs on `main` only. The token is made only when there is a commit to push and is limited to this repository. The commit message ends with `[skip ci]`: an app's push starts workflows, the workflow token's did not, and the `release` job already tests that commit. The checkout no longer keeps the workflow token.

Not changed: what is released and when.

Verification: the workflow parses and its plan script compiles (checked on a cluster pod). Not run: Actions is off in this repository since 2026-12-31, and the environment has no key yet. The first release after both is the real test.

Transparency Report: AI model Claude Fable 5.2 (Claude Code). Actions: rewrote the push, wrote this entry. Oversight: the owner's decision of 2027-01-01 on who pushes the version commit; pull request review.

## 2026-12-26: the stored PyPI token is gone

Changed: `.github/workflows/publish.yml`, AUDIT and QUICK_FACTS. The secret `PYPI_API_TOKEN` of the `pypi` environment was deleted, so the steps that used it are gone. The stored token also finished an upload that had stopped halfway; now a second run does (review of #141). No SDK source changed.

Verification: PyPI's provenance record of 0.14.11 names this repository, `publish.yml` and the environment `pypi`; no other workflow here reads the secret. The two registry checks were run against PyPI for 0.14.11 and a version that does not exist, and against an answer with the wheel only. Not verified: a release with this workflow; the next one shows it.

Transparency Report: AI model Claude Opus 5.6 (Claude Code). Actions: checked the last releases and the workflow, deleted the secret, wrote these notes. Oversight: the owner approved the deletion; no line-by-line human review.

## 2026-12-26: a timing test no longer fails on a slow runner

Changed: `tests/test_ask_windows.py`, `docs/follow-the-computer-porting.md` (how Rust treats a reply that is going out). No SDK source: no version, no release. Why: `test_ask_windows_are_clipped_to_original_budget` gave a question 40 ms; a CI runner took longer and Python 3.11 failed on #139. It now gives 500 ms and still ends far before the ten-second settle window it guards against.

Verification: the file run three times, 31 passed each time.

Transparency Report: AI model Claude Opus 5.6 (Claude Code). Actions: the test, the note in the porting guide and this entry. Oversight: task set by the owner; CI; no line-by-line human review.

## 2026-12-26: a session follows a sleep and a new network

Changed: `src/thalovant/_moves.py` (new: `Moves`, `own_addresses`), `src/thalovant/session.py` (`AsyncHubSession.run`, `_run_watching`, `_keep_up`, `_leave_behind`, `_close_left`, `_under_way`, `on`, `LinkSupervisor.moved`), `tests/test_moves.py` (new), `docs/follow-the-computer-porting.md` (new), `contracts/sdk-parity.json`. Ported from the Rust SDK 0.19.22. Here several questions can run at once, so the link is replaced when the last call has ended.

The parity reference moves from `6b71813d4c50` to `ebc9e9832711`. No version change: the release workflow sets it on merge.

Verification: `tests/test_moves.py` (17 tests; undoing each of twelve parts of the change makes one of them fail), the full suite, `ruff`, `mypy` and `scripts/check-sdk-parity.py`. A process with a session on the in-process hub was frozen for 25 s, three times: a new link 0.76 s after it woke up, of which 0.75 s is the settle window. With the old connection gone silent behind a proxy, the new link was up 0.76 and 1.75 s after the move, in two runs. A real sleep of a computer and a real hub were not tried.

CodeRabbit's review of the first version led to: a sleep during a dial is seen; the wait for an old link to close is bounded; a link that a question brought up is the one followed; a reply that fails leaves the link to the question on it; `on()` reaches a link that is still settling. Not changed: `HubSession` keeps its own rule for a failed reply. The second review: `close()` cancels the close of an old link itself, not only what waited for it, and a handler that is unsubscribed while the old link still closes comes off that link too; the porting brief names the calls that hold a link and the dials that are not tried again.

Transparency Report: AI model Claude Opus 5.6 (Claude Code). Actions: wrote the change, the tests and these notes. Oversight: task set by the owner; CI; no line-by-line human review.

## 2026-12-26: the release tries PyPI trusted publishing before the stored token

Changed: `.github/workflows/publish.yml` (job `publish`: step `Publish to PyPI with trusted publishing` now runs first and may fail while `PYPI_API_TOKEN` exists; step `Publish to PyPI with the stored token` runs only when that step failed; step `Say how the upload was made`), `QUICK_FACTS.md` (the release line said trusted publishing; the uploads were made with the token), `AUDIT.md`.

Why: PyPI's provenance pages for `thalovant` 0.14.8, 0.14.9 and 0.14.10 answer 404, so those releases were uploaded with the stored token. The workflow used the token whenever it existed, so registering a trusted publisher on PyPI changed nothing until the token was deleted, and deleting it first risked a failed release. Now the first release after the registration uses it by itself and prints that the token can go.

No file under `src/` changed: no version, no release, no parity round.

Verification: `actionlint .github/workflows/publish.yml` clean. The path itself runs only in a release; the next one says in its summary whether trusted publishing worked (a notice) or failed and the token upload completed (a warning).

Transparency Report: AI model Claude Fable 5.2 (Claude Code). Actions: read PyPI's provenance records, changed the workflow and these notes. Oversight: task set by the owner ("fix all the remainings"); CI on the pull request; no human review of the diff before merge.

## 2026-12-25: review comments left open on merged pull requests

Changed: `src/thalovant/_question.py` (`SendGate`, `AskBudget`, the marks on a question never sent), `_hive.py` and `_link.py` (the gate is asked under the send lock), `client.py` and `session.py` (one deadline, one window, a question withdrawn without its link), `errors.py` (`_TooLateError`, private), `protocols.py` and `control.py` (redaction), `identity.py` (a blank port), `tests/test_question_deadlines.py` (new), `tests/test_identity.py`, `tests/test_control.py` (one expectation changed: a URL that does not parse in a hub map is cut, no longer kept with its credentials; one new test for the printed form of a create result), `contracts/sdk-parity.json`, `docs/question-deadlines-porting.md` (new), `docs/reference/client.md`, CHANGELOG (also the release dates of headings that still said "Unreleased"), FAQ, AUDIT. Of twenty-six open comments fourteen were already fixed, eleven needed a change (one of them partly fixed before) and one is kept. Account in `AUDIT.md`.

The parity reference moves from `afabee10879a` to `6b71813d4c50`. No version change: the release workflow sets it on merge.

Verification: fifteen related test files on Python 3.12, 578 passed. The three changed test files against `main`: 30 failed, 165 passed; of the 15 tests in `tests/test_question_deadlines.py` 14 fail there, three of them only because they use helpers `main` does not have. `ruff`, `mypy` and `scripts/check-sdk-parity.py` pass. The full suite runs in CI. Not tried against a real hub. The automated review of the first version found a pause that could outlast the timeout by up to two seconds (fixed, `test_the_pause_before_another_look_does_not_outlast_the_question`) and two sentences that promised too much (corrected). Four more findings, reported while the other SDKs were compared with this one, were reproduced and fixed here so that the reference moves once: a port of spaces, characters around the userinfo that were lost, and two paths taken for a user (`mqtt:/a@b`, `mqtt:///a@b`). Every input and output in the porting brief was run through the code.

Transparency Report: AI model Claude Opus 5.6 (Claude Code). Actions: judged the comments, wrote the change, the tests and these notes. Oversight: task set by the owner; CI and the automated review; no line-by-line human review.

## 2026-12-24: `emit`, `utter`, `doctor` and `health` reported success on a link the hub had refused

Changed: `src/thalovant/_hive.py` (`AsyncHiveMindTransport`: `accepted`, `settle`, `verdict`, `_begin_settling`, `_window_closing`, and `_Verdict`, the hub's verdict kept per session; `refusal_after_handshake` takes the session's handshake kind; the carriers say whether each request is answered), `_link.py` (`Link.settle`, `Link.verdict`), `client.py` (`AsyncThalovantClient._publish`, used by `emit` and every other fire-and-forget send; `_with_reconnect` raises a refusal as itself; `healthcheck` and the `connect` check of `doctor` wait for the hub's verdict, on both clients), `cli.py` (`_print_sent`; `--json emit` and `--json utter` print JSON on success and on failure; `health` and `doctor` open the connection themselves and `health` prints a refusal as `failed`), `tests/fake_hub.py` (a hub that reads the client's frames, or waits, and then refuses its key, and can leave the connection open under a close with no status), `contracts/sdk-parity.json` (reference digest, `runtime` capability), `CHANGELOG.md`, `FAQ.md`, `QUICK_FACTS.md`, `AUDIT.md`, `SUGGESTIONS.md`, `docs/cli.md`, `docs/quickstart.md`, `docs/reference/client.md`, `docs/api-reference.md`, `docs/sent-means-accepted-porting.md` (new).

Cause: after an XX handshake the client is ready when it has written its last message; the hub's verdict on the client's key comes after, as silence or a close. A send wrote its frame and returned before the close arrived, and the health check and the doctor read the link's state in the same gap. Full account in `AUDIT.md`.

Review: the automated review of the first version found six points (a swallowed refusal after a second dial, a timeout during teardown counted as acceptance, two JSON objects when closing failed, and three gaps in the docs). All six were right and are fixed, the three in code each with a test. A second review, done by the agent itself before the last push, found four more ways to lose or misplace a refusal (an event loop held up past the window, a teardown starting as the close arrives, a caller's `close()` crossing the refusal, a later dial given an earlier refusal); each is fixed with a test, listed in `AUDIT.md`. The automated review of that push found five more points on the same ground (a loop held between the two timer steps, the send asking about the current session instead of its own, one slot for the last refusal, a teardown that woke the wait late, a wording in the porting brief) and asked for a check of a sixth (another send's redial cleanup taken for the caller closing), which was real. All are fixed, the five in code each with a test. An independent read-only review of that push by a second agent found four more (a close with no status that the socket holds back, a refusal read after the next dial began, a wait on another event loop that never ended, the sync health check asking a caller's transport on the wrong thread); all four are fixed with tests. The automated review of that push then found two more in code (a failed write ending the verdict before the reader had the close; a health check saying `ok` for a session nobody had confirmed) and two in the wording of the contract and of `AUDIT.md`; all four are fixed, the two in code with tests. The independent review also named a case that is left as documented: a caller's `close()` crossing a refusal the reader has not read yet (`AUDIT.md`).

The parity reference moves from `3d1da709c8ed` to `afabee10879a`. Every consumer records the new digest; the `runtime` capability now states the rule, so each SDK with a runtime client checks its own sends, health check and diagnostics (`docs/sent-means-accepted-porting.md`). No version change in this pull request: the release workflow sets it on merge.

Verification: `tests/test_sent_means_the_hub_has_it.py` (75 tests; against `main` 70 fail; the five that pass are the happy paths (`sent` three times, and `health` and `doctor` saying `ok`) and the check that the sync health check asks a caller's transport on the caller's thread, which `main` did and an earlier commit of this branch did not), full `python -m pytest -q` on Python 3.12 (2025 passed, 1 skipped), `ruff check src tests scripts`, `mypy`, `scripts/check-sdk-parity.py`. Latency against the in-process hub, median of 15: first send on a link just opened with XX 0.1 ms before and 751 ms now; on a paired link and on an established link 0.1 ms before and now. `healthcheck()` after `connect()`, measured the same way: 0.0 ms before and 751 ms now on first contact, 0.0 ms before and now on a paired and on an established link. Not tried against a real hub: the refusal is reproduced with a local fake only.

Transparency Report: AI model Claude Fable 5.2 (Claude Code). Actions: reproduced the fault with a local fake hub, found the cause, wrote the failing tests, the change, the measurements and these notes, answered the automated review, and read the other SDKs for the same fault. Oversight: none by a person yet; the pull request is open for review and was not merged by the agent.

## 2026-12-17: a redial that hangs blocks neither questions nor close()

Changed: `src/thalovant/session.py` (`HubSession`: the dial runs on its own thread, single-flight, and `_lock` is no longer held across it; `AsyncHubSession`: single-flight dial task, `close()` cancels it; `OriginPreference.close()` does not wait for a dial), `contracts/sdk-parity.json` (reference digest), `tests/test_session.py` (a test double gained `acquire`/`release`). Cause: `HubSession._ensure` held `_lock` across `connect()`, and `AsyncHubSession.connect` held its guard, so a question that gave up on a redial left the lock held.

Verification: `tests/test_redial_does_not_block.py` (16 tests; the connection is cut and the port handed to a listener that accepts and stays silent; the first 11 fail without the change), full `pytest -q`, `scripts/check-sdk-parity.py`.

Transparency Report: AI model Claude Sonnet 5.5 (Claude Code). Actions: wrote the failing tests, the change and these notes. Oversight: task set by the owner; merged on green CI under his standing permission, no human code review.

## 2026-12-17: a question asked while the hub link is down waits for the link

Changed: `src/thalovant/_question.py` (new: the 6 s window and its pauses), `client.py` (`AsyncThalovantClient._ask_reserved`), `session.py` (`HubSession._client_for_question`, `AsyncHubSession._link_for_question`), `_hive.py` and `errors.py` (`_NotSentError`: a link gone before the first byte), `contracts/sdk-parity.json`, `CHANGELOG.md`, `FAQ.md`, `AUDIT.md`, `SUGGESTIONS.md`. Ported from the Thalovant Mini firmware (thalovant-esp32 #88). Measured first on `main` against the in-process hub: a question asked while the hub was away for 1.5 s was lost by the client and by both sessions, and so was one whose socket closed between the readiness check and the write.

Verification: `tests/test_question_over_a_dropped_link.py` (10 tests; the connection is cut and the hub's port closed and reopened), full `pytest -q`, `scripts/check-sdk-parity.py`. Not tried on a Mark II.

Transparency Report: AI model Claude Sonnet 5.5 (Claude Code). Actions: surveyed, wrote the failing tests, the change and these notes. Oversight: task set by the owner; merged on green CI under his standing permission, no human code review.

## 2026-12-15: default port and its spellings made the same in every SDK

Changed: `src/thalovant/identity.py` (`from_mapping` also reads `defaultPort`), `tests/test_identity.py` (`test_identity_default_port_is_5679_and_every_spelling_is_read`), `contracts/sdk-parity.json` (`identity.py` reference digest), `CHANGELOG.md`, `AUDIT.md`. Measured first: seven of eight SDKs default to 5679 (Python, Node, Go, Kotlin, .NET, Swift, embedded-C); only Rust used 443. The control-plane sign-in writes `default_port: 443` explicitly in every SDK, so real hubs do not depend on the default. (Corrected 2026-12-25: in Python that is so only when the API's answer has no `initial_identify`; with one, the port comes from it, and is 5679 when it names none. The other SDKs and real answers were not checked.) Decision: 5679 everywhere, all four spellings everywhere.

Verification: `tests/test_identity.py` (35 passed), `ruff check`, `scripts/check-sdk-parity.py`.

Transparency Report: AI model Claude Sonnet 5.5 (Claude Code). Actions: counted the defaults and aliases in the eight SDKs, made the change and test, wrote the notes. Oversight: decision confirmed by the owner; PR review pending.

## 2026-12-15: `https:user:pw@host` kept its password in redacted output

Changed: `src/thalovant/protocols.py` (`_SLASHLESS_USERINFO` accepts no slash after a special scheme, case-insensitively), `tests/test_identity.py` (`test_redact_credentials_handles_single_slash_and_backslash_forms`, five new cases), `contracts/sdk-parity.json` (`protocols.py` reference digest), `CHANGELOG.md`, `AUDIT.md`. The Go, Rust, Kotlin, .NET and Swift SDKs have the same gap; they are fixed in their own pull requests, and every consumer records the new reference digest.

Verification: `tests/test_identity.py` and `tests/test_control.py` (149 passed), `scripts/check-sdk-parity.py`; full `pytest -q` in the pull request.

Transparency Report: AI model Claude Sonnet 5.5 (Claude Code). Actions: reproduced the leak on 0.14.3, changed the pattern, wrote the tests and notes. Oversight: none yet; PR review pending, not merged by the agent.

## 2026-12-15: `repr()` of a `ThalovantIdentity` leaked a password in `default_master`

Changed: `src/thalovant/identity.py` (`ThalovantIdentity.__repr__` shows `default_master` with `user:password@` removed; the dataclass-generated repr printed it as written), `src/thalovant/protocols.py` (`_redact_credentials` also strips userinfo from `https:/user:pw@host` and `https:\\user:pw@host`), `contracts/sdk-parity.json` (the `identity.py` and `protocols.py` reference digests are refreshed; no capability or consumer record changes), `CHANGELOG.md`.

Reported privately by Akrem Ziani ([@akremziani](https://github.com/akremziani)) with a script. The Node SDK (`customInspect`/`toString` in `src/identity.ts`) and the Rust SDK (`impl Debug for Identity`) already redact `default_master`; their tests were not run for this change. Not changed: the default-port difference from the same report (Python and Node 5679, Rust 443; aliases differ), which changes behaviour for existing identity files and needs its own decision.

Verification: `tests/test_identity.py` (`test_identity_repr_hides_userinfo_of_default_master`, `test_redact_credentials_handles_single_slash_and_backslash_forms`), `scripts/check-sdk-parity.py` ("SDK parity reference verified"), full `pytest -q` in a clean venv: 1901 passed before the digest refresh, plus 9 parity-gate failures that the refresh clears (48 passed in `tests/test_sdk_parity_contract.py`). `tests/test_config_concurrency.py` and `tests/test_listing.py` need the `thalovant_languages` package, which was not installed.

Transparency Report: AI model Claude Sonnet 5.5 (Claude Code). Actions: reproduced both findings, wrote the fix, tests, changelog and digest refresh, opened the pull request. Oversight: none yet; PR review pending, not merged by the agent.

## 2026-12-14: Dependabot leaves the ovos-spec-tools reference cap alone

Dependabot #123 raised the `dev` extra's ovos-spec-tools cap from `<1.17` to `<1.21`, and every Python test job failed: `tests/test_language_matching.py::test_matching_agrees_with_ovos_spec_tools_over_a_sweep` stops at `('ar', ['und-Arab'])` (the SDK gives `und-Arab`, 1.20.0a1 gives `None`). Measured locally with 1.20.0a1: 20 of the 57x57 single-tag pairs and 11 shared vector cases differ (AUDIT.md). The cap is deliberate (the `pyproject.toml` comment and AUDIT.md): following the new reference changes the `listing` vectors in every SDK. `.github/dependabot.yml` now ignores ovos-spec-tools 1.17 and later; #123 is left open for the owner to close. Nothing in the package changes, so there is no parity obligation.

Verification: `python -m pytest -q tests/test_language_matching.py` on `main` (ovos-spec-tools 1.16.x) passes; the same file with 1.20.0a1 fails as on CI.

Transparency Report: AI model Claude Opus 5.5 (Claude Code). Actions: read the CI log, measured the divergence between `thalovant._language.closest_lang` and ovos-spec-tools 1.20.0a1, wrote the ignore rule and the AUDIT/maintenance entries. Oversight: none yet; the pull request awaits the owner's review.

## 2026-12-14: CodeRabbit on PR 124: the host kept as written; README on query strings

Changed: `src/thalovant/protocols.py` (`_redact_credentials` removes only `user:password@` from the network location, so IPv6 brackets, a malformed port and an empty host are handled; [thread](https://github.com/thalovant/thalovant-python-sdk/pull/124#discussion_r4915577476)), `README.md` (`as_dict()` keeps query strings; [thread](https://github.com/thalovant/thalovant-python-sdk/pull/124#discussion_r4915577401)), `CHANGELOG.md`, `AUDIT.md`.

Also checked in the same sweep (CodeRabbit comments of 2026-12-07 to 2026-12-14): the five open threads on PR 122 are fixed on `main` by PR 124; [PR 121's thread](https://github.com/thalovant/thalovant-python-sdk/pull/121#discussion_r4860344491) on the cryptography `ignore` rule is not taken: a fix proposed by Dependabot would raise the cap or the floor, which `pyproject.toml` refuses on purpose (Intel Macs have no wheel past 48.0.1; the PKCS#7 advisory is not reachable from the SDK), and Dependabot alerts still report advisories.

Verification: see the pull request (`pytest -q` and `ruff check src tests`).

Transparency Report: AI model Claude Opus 5.5. Actions: checked each CodeRabbit comment against `main`, rewrote the helper, added the test and the notes. Oversight: none yet; PR review pending, not merged by the agent.

## 2026-12-14: CodeRabbit follow-up to PR 122: two userinfo gaps, a docstring, an FAQ answer

Changed: `src/thalovant/identity.py` (`ThalovantIdentity.as_dict()` redacts `default_master` without secrets), `src/thalovant/control.py` (`_without_url_userinfo` handles `//user:password@host`; the `_drop_echoes` docstring says it removes members, not text), `README.md` (what `as_dict()` redacts), `FAQ.md` (`result.get("ai_disclosure")` for `login_with_browser()`/`interactive_login()`, the attribute for `poll_device_login()`). Why: CodeRabbit's six comments on the merged PR 122; the CHANGELOG, intercom guide and FAQ privacy wording were already fixed in `2b6e679`, the rest were still open on `main`. `contracts/sdk-parity.json` reference: `control.py` and `identity.py` AST hashes, digest `98ab2609ccfd` -> `bd189d3b29e1`; consumers acknowledge it in their next parity round.

Verification: `python -m pytest -q` (Python 3.12): 1897 passed, 1 skipped; `ruff check src tests` clean. New test: `tests/test_control.py::test_bootstrap_default_as_dict_strips_scheme_less_and_default_master_userinfo`.

Transparency Report: AI model Claude Opus 5.5. Actions: checked each CodeRabbit comment against `main`, fixed the code and docs still affected, added the test, refreshed the reference snapshot. Oversight: none yet; PR review pending, not merged.

## 2026-12-14: intercom error privacy, `detail` from `message`, `fields` vectors (0.14.2)

Carried out the open `SUGGESTIONS.md` items that were small and clearly worth doing, privacy first:

- An intercom error drops every `input` and `ctx` member of the API's body, at any depth (`_drop_echoes`, `_is_intercom_path`, `_api_error(..., without_echoes=)` in `src/thalovant/control.py`).
- Found while testing it: `ThalovantAPIUnreachableError` was raised `from None` inside the `except` block, so the transport's exception (for requests, with the request body on `.request`) stayed on `__context__`. Both senders now raise after the handler.
- `ThalovantAPIError.detail` falls back to `message` (`_problem_fields`, `src/thalovant/errors.py`).
- `contracts/conformance/api-error-vectors.json`: `fields` in every expectation and eight new cases; `tests/test_api_error_vectors.py` records `fields`.
- `ApiToken.ai_disclosure` (the API's `DeviceTokenResponse`/`NativeTokenResponse` carry it: thalovant-api `app/schemas/auth.py`, read only).
- `BootstrapIdentityResult.as_dict()` strips URL userinfo; `NativeSignIn.code_from` compares the port.
- Already present, so not changed: a 429's wait (`retry_after_seconds`, from the body or the `Retry-After`/`RateLimit-Reset` header) and `wait_for_operation` riding it out.
- Parity reference `e1c20e173380` -> `98ab2609ccfd` (`contracts/sdk-parity.json`, `contracts/conformance-results.json` re-recorded by the suite); porting brief `docs/0.14.2-porting.md`. The Rust SDK ports it in the same round; the other consumers are one reference behind until they do, which the release gate refuses.

Verification: `python -m pytest -q` (Python 3.12): 1895 passed, 1 skipped, 1 timing failure under a load average of 45 (`test_ask_windows.py`, 80 ms settle window), which passed 3 of 3 alone; `ruff check src tests scripts`, `mypy` (strict) and `scripts/check-sdk-parity.py` pass. Each new privacy test fails with its fix switched off (checked for the intercom scrub).

Transparency Report: AI model Claude Opus 5.5 (Claude Code). Actions: wrote the code, tests, vectors, parity record and docs from `SUGGESTIONS.md`; read the API's schemas and error middleware to match the real problem shapes. Oversight: none yet; the pull request awaits the owner's review. Not published, not tagged.

## 2026-12-09: Dependabot leaves the Intel-Mac cryptography cap alone

Dependabot #120 raised the Intel-Mac line's cap from `<49` to `<52`. PyPI shows that cryptography 49.0.0, 50.0.0 and 51.0.0 publish no x86_64 or universal2 macOS wheel (48.0.1 publishes universal2), so the SDK would have fallen back to a source build that needs Rust, and could not be installed on an Intel Mac. #120 is closed; `.github/dependabot.yml` now ignores cryptography 49 and later. Nothing in the package changes, so there is no parity obligation.

Transparency report: AI model Claude Opus 5.5 (Claude Code). Actions: checked the wheels on PyPI, closed #120, wrote the ignore rule. Oversight: the owner chose to close #120 and stop repeats.

## 2026-11-28: a lasting hub session id (0.14.0)

A reply a hub sends later (a reminder) was lost once the client reconnected: the hub addresses a connection by `name::session_id` and the session id was new on every WebSocket or HTTPS connection. `hub_session_id` keeps the caller's id (`src/thalovant/_hive.py`, `client.py`, `transport.py`; `tests/test_hub_session_id.py`). Reproduced and checked against hivemind-core 5.3.10a1, hivemind-websocket-protocol 1.0.6a1 and hivemind-ovos-agent-plugin 0.5.3a1 on one machine with shortened timings: a reply set before a clean reconnect is lost without the option and delivered with it. Not covered: a client back within about a minute of a silently dead link is renamed by the hub until its next connection. The user agent is part of the name too, so it must stay fixed. A client-side second reconnect for that case was written and dropped after two independent reviews: it could lose replies that arrive without the option. Parity reference digest `5a17762611ba`; not ported to the other SDKs (`docs/lasting-session-id-porting.md`).

Transparency Report: AI model Claude Sonnet 5.5; actions: wrote the code, tests, docs and parity record; oversight: three independent reviews by a second agent (two of the earlier design, one of this one: release after two documentation fixes), and CI before release.

## 2026-11-15: validation of 0.13.0 and a documentation patch (0.13.1)

Installed `thalovant` 0.13.0 from PyPI and ran the connector flow against a local mock: `repr`, `str` and f-string of the result and `ThalovantIdentity`, and `ThalovantControlPlane`, print no secret. `as_dict(include_secrets=False)` leaves `hub` and `selected_endpoint` as received (a URL written `user:pass@host` would pass through). Not changed here: a code change in the reference moves the parity snapshot every consumer must acknowledge; proposed in `SUGGESTIONS.md`. Changed: the `jellyfin` and `music_assistant` connector ids in `src/thalovant/control.py` (comment) and `docs/home-link-porting.md`. `check-sdk-parity.py` with all consumers verified.

Transparency Report: AI model Claude Sonnet 5.5; actions: ran the published package, edited one comment and one doc line, wrote the entries; oversight: PR review and CI only.

## 2026-11-14: Home bridges and the connector gateway API (0.13.0)

`CONNECTION_TYPE_CONNECTOR`, a replay-aware `create_client_identity` (`ThalovantCredentialsNotReplayedError`, `BootstrapIdentityResult.replayed`, `serves`, `serves_warning`), `ConnectionProblemCode` and six typed errors for the new refusals (`src/thalovant/control.py`, `src/thalovant/errors.py`), the `connector-connections` parity capability and its porting brief (`docs/home-link-porting.md`). Tests: `tests/test_connector_connections.py` (19). Depends on thalovant-api #521, which is not deployed; nothing here needs it.

Transparency Report: AI model Claude Sonnet 5.5; actions: wrote the code, tests, parity record and docs from the API's pull request; oversight: none yet, review pending.

## 2026-11-12: Intercom review fixes, round 2 (CodeRabbit, PR 114)

**Code** (`src/thalovant/control.py`, `src/thalovant/errors.py`): `_error_kind` maps an intercom problem code before the generic 403 "Insufficient scopes" refusal, so a 403 that names `urgent_scope_required` is `ThalovantUrgentScopeRequiredError` (still a `ThalovantAuthError`); `_problem_member` skips a top-level `null` or wrong-typed member and reads the one inside `detail` (a 502 `{"announcement_id": null, "detail": {...}}` keeps its id); `_BlockingSender.send` now runs the requests-style `session.request` (and the bounded body read) on a worker thread (`asyncio.to_thread`, helper `_send_blocking`), so a stalled read no longer holds the event loop and the `asyncio.wait_for` deadline in `announce(wait=True)` takes effect; the abandoned read ends with the session's own `timeout`. Tests: `tests/test_intercom.py::test_the_wait_deadline_bounds_a_stalled_read_through_a_requests_style_session`, `::test_a_requests_style_session_is_read_off_the_event_loop_thread`, `::test_the_urgent_scope_code_wins_over_the_generic_insufficient_scopes_refusal` and `::test_a_top_level_null_or_wrong_type_does_not_hide_the_member_inside_detail` (each fails without its change). The reference digest moved to `a0722fec2c54` (`contracts/sdk-parity.json`). **Docs** (guide, README, docstrings, FAQ, porting notes, API reference, AUDIT): the constant-key paragraph names both outcomes (same request: replay with the stored status; changed request: 409); the replay that recovers an announcement id is `wait=False` (a `wait=True` repeat polls again); `cancel_announcement` is documented as open to the owner, a manager, a plain member, an administrator and an impersonated session (`app/routes/intercom.py` `cancel_announcement` uses `_load_hub` only, and `tests/test_intercom_security.py::test_a_plain_member_may_read_but_not_enable_consent_or_announce` cancels as a plain member); the README example cancels only `if urgent.sending` and picks a speaker with `can_play`; the 502 and `too_many_targets` recovery text no longer says a `failed` record proves nothing was spoken, and the FAQ says to reuse the key created before the first call. **One suggestion declined**: the review asked to remove "`intercom:send` implies `intercom:read`", but the API grants it (`thalovant-api` `app/auth/utils.py:232` `expand_granted_scopes`, applied to every token at `app/auth/deps.py:236`; `CONSOLE_API_NOTES.md` 9.1), so the opposite statements ("`wait=True` needs `intercom:read` as well", "a send-only token fails the first poll") were the defect and were removed everywhere in this repo.

Transparency Report: AI model Claude Sonnet 5.5; actions: fixed the review findings, verified the scope and cancel rules against the API source, added tests, refreshed the parity reference; oversight: none yet, review pending.

## 2026-11-11: Intercom final API (platform security review)

Aligned the Python reference with the final Intercom API (`thalovant-api` `feature/intercom-console`, `CONSOLE_API_NOTES.md` section 9, contract sections I and J). **Models** (`src/thalovant/intercom.py`): `IntercomSpeaker` gains `kind`, `can_play` and `policy_synced`; `IntercomSpeakerList` gains `policy_synced` and `unavailable_reason` (now also `platform`); `IntercomDelivery` gains `detail`; `Announcement` gains `replayed`. **Scope** `intercom:urgent` is documented everywhere the scopes are listed (guide, API reference, README, QUICK_FACTS, FAQ, porting brief) with constants `INTERCOM_READ_SCOPE`, `INTERCOM_SEND_SCOPE`, `INTERCOM_URGENT_SCOPE`. **Errors** (`src/thalovant/errors.py`, `_INTERCOM_ERROR_KINDS` in `src/thalovant/control.py`): `IntercomProblemCode` and a typed error for each of `urgent_scope_required`, `intercom_urgent_busy`, `skill_not_installed`, `not_a_speaker`, `reserved_name`, `hub_locked`, `impersonation_not_allowed`, `too_many_targets`, `intercom_unavailable`, `intercom_disabled_platform`, `intercom_not_configured`, `managed_client`; `ThalovantNotCancellableError.announcement_status`; the code decides the kind whatever the status. **Validation**: `announcement_text()` now applies the API's rule (NFC, trimmed, 1-280, no `<` `>`, Cc/Cf/Cs/Co/Zl/Zp refused except the two joiners); quiet hours on need a valid IANA timezone and `start != end` (`_timezone()`, `IntercomDnd.as_dict()`); unknown `dnd` keys are refused; target lists are capped at 50 names of 64 characters; `lang` is checked; `idempotency_key()` caps the key at 128 printable ASCII characters. **`announce`** reads the `Idempotency-Replayed` header through the new `_request_with_headers` and keeps `replayed` after `wait`.

Verification: `python -m pytest -q` on Python 3.12, 1828 passed, 1 skipped (the earlier 1730 plus 98 new, all in `tests/test_intercom.py`; one earlier run under heavy machine load failed 6 timing tests that pass alone and in the clean run); `ruff check src tests scripts` and `mypy` clean; `scripts/check-sdk-parity.py` verifies the reference. The reference digest is `69badc4fb072703e675ce50ae3a09765bf49cbf65efcc2fef5befb46f2b32a8c`; Node, Go, Rust, MCP, Swift, Kotlin, .NET and embedded-c acknowledge it in their own parity files.

Not verified against a live API: the loopback fake API is built from the producer's notes and the API source (`app/schemas/intercom.py`, `app/routes/intercom.py`).

Transparency Report: AI model Claude Sonnet 5.5; actions: implemented the final API for the Python SDK (code, tests, docs, parity reference); oversight: none yet, review pending.

## 2026-11-11: Intercom amendment 2 (client-side security review, contract section J)

Added `cancel_announcement` (sync and async; `POST .../announcements/{id}/cancel`), `Announcement.hub_confirmed` (optional), the `cancelled` status, `ThalovantNotCancellableError` (409 `not_cancellable`) and `ThalovantHubUnreachableError.announcement_id`. `announce` sends its POST with a timeout of at least 25 s (`INTERCOM_ANNOUNCE_MIN_TIMEOUT`, `_request(timeout=...)`), because the API waits up to 10 s for the hub (review M2). New `thalovant.intercom.intercom_id` refuses `.`, `..`, empty ids and ids holding `/`, `?`, `#`, a backslash or a control character before any request, for hub, client and announcement ids (review L1); `_intercom_path` and `_intercom_id` in `src/thalovant/control.py` use it. Docs: every example uses a fresh `uuid4` key; the guide, README, FAQ, api-reference and porting brief say that the same key replays the stored result and never re-sends, that a replayed `failed` stays `failed`, that a deliberate second send needs a new key, and to read the announcement after a 502 (review H3); the wording no longer says "nothing listens" or "stops every announcement at once" (contract J7). Tests (`tests/test_intercom.py`, 108 now): cancel route/body/scope/409, `hub_confirmed` parsing, 502 `announcement_id`, the timeout floor (a spy on the sender, and a slow loopback reply), unsafe ids on every call (sync and async), a replayed failed announcement, and two doc guards (no literal idempotency key in README or docs; no over-promising phrases). Verification: full suite, `ruff`, `mypy` and `scripts/check-sdk-parity.py`; the reference digest moved, see `contracts/sdk-parity.json`. Not done (not in section J): review L5 and L6, a `replayed` flag (`SUGGESTIONS.md`).

Transparency Report: AI model Claude Sonnet 5.5; actions: implemented contract section J for the Python SDK (code, tests, docs, parity record); oversight: none yet, review pending.

## 2026-11-11: Intercom review fixes (CodeRabbit, PR 114)

`announce(wait=True)` validates `wait_timeout` and `poll_interval` (finite numbers; a bool, string, NaN, infinity or a negative `wait_timeout` is refused) before the POST, and the deadline now bounds each status read (`asyncio.wait_for` on the remaining time) and starts no read once the sleep used up the wait. Target lists must be sequences of names, never a bare string (`{"speakers": "ab"}` is refused, not split), and a speaker's `dnd` needs a real boolean `enabled` (an invalid or missing one raises `ValueError`; the API replaces the whole DND object and stores a missing `enabled` as false). Docs: `wait=True` needs `intercom:read` too and a poll can fail after the POST (reuse the idempotency key), 402 is listed with 403 `plan_limit`, and the 502 `hub_unreachable` docstring no longer says a retry is safe. Tests: `tests/test_intercom.py` asserts status codes separately from optional codes, plus new cases for each change. Verification: the full suite, `ruff`, `mypy` (only the missing PyYAML stubs of this environment remain) and `scripts/check-sdk-parity.py`; the reference digest moved, see `contracts/sdk-parity.json`.

Transparency Report: AI model Claude Sonnet 5.5; actions: fixed the review findings, added tests, refreshed the parity reference; oversight: none yet, review pending.

## 2026-11-11: Intercom (0.12.0)

Added `thalovant.intercom` and seven control-plane methods (sync and async) against section B of the intercom contract, three typed errors, the `intercom` parity capability, docs (`docs/guides/intercom.md`, `docs/reference/intercom.md`, `docs/intercom-porting.md`, api-reference, README, QUICK_FACTS, FAQ, CHANGELOG). Verification: `tests/test_intercom.py` (loopback fake API), the full suite, and `scripts/check-sdk-parity.py` (see SDK_NOTES for totals). The API was built in parallel: the announcement-list shape (`items`/`next_cursor`) is an assumption, accepted with `data`/`cursor` too.

Transparency Report: AI model Claude Sonnet 5.5; actions: wrote the module, methods, tests, docs and parity record from the contract; oversight: none yet, review pending.

## 2026-11-08: Final producer revision of #113, from the consumer ports

While fixing their own review threads, the Node (#110), Go (#90), .NET (#54) and Rust ports found gaps in the reference. The lead passed them on. This revision folds them in and gives the final candidate.

| From | Finding | Outcome |
| :--- | :--- | :--- |
| Node | A path joined with `urljoin(api, path.lstrip("/"))` can leave the API's origin | Fixed in the request layer. `_send` refuses every request whose resolved origin (scheme, host, port) is not the API's. Every caller passes an API path, ids quoted and `links.self` reduced to an id, so nothing legitimate is refused. Test: `test_no_request_leaves_the_api_origin`. There is no vector: the configuration rule refuses such a `token_endpoint` first, so no browser-login case can reach the request layer. |
| Node | `authorization_endpoint` on port 0 was usable | Fixed. Config vector added. |
| Node | A callback `error` that contains the state | Already covered by the RFC 6749 allow-list. Pure case added: `callbacks/an error that contains the state is not kept`. |
| Node | In `auto`, fall back to device login when the listener cannot bind | Not adopted. Binding `127.0.0.1:0` on a machine with a browser essentially never fails. When it does, the loopback stack is broken, and a silent device login would hide it. Every port would also need bind-failure injection. Recorded in the porting brief. |
| Node | `interactive_login` has no `prompt` | Not changed, as agreed. It needs a design decision (a URL for the browser, a code for the device). Recorded in the porting brief. |
| Go | A broken percent-escape in `token_endpoint` (`/v1/%zz`) | Fixed. Every `%` must be followed by two hex digits, so `auto` falls back before the consent page. Three config vectors. |
| Go | The tab's 60-second bound, which the first brief stated | The brief's "What changed since 49744ee385bf" now says outright: drop it, and the tab waits until the sign-in ends. |
| Go | HTTP/2 can replay the exchange's body | One paragraph in the brief: check for transport-level retries of the exchange. aiohttp (HTTP/1.1) never resends a POST. A caller's own requests session would resend one only with a retry policy that allows POST. |
| .NET | A host that will not parse to a real hostname (`https://%/authorize`) | Fixed. `_real_host` accepts only these: IPv6 between brackets; IPv4, whenever the last label is numeric; or ASCII letter, digit and inner-hyphen labels (`xn--` for international names, at most 253 characters). Eight config vectors, three of them usable. |
| Rust | A connection closed with bytes unread resets, and macOS loses the answer (an oversized head's 400) | Confirmed on Linux too: from a 200 KB head the 400 arrives but the connection ends in `ECONNRESET`, and a 404 left with an unread POST body does the same. Fixed in `_answer` (`_loopback.py`): after every answer the listener shuts its write side, then reads and drops what the browser still sends until it closes, at most 2 s / 1 MiB. Tests: `test_an_early_answer_is_not_lost_to_a_reset` (oversized head, unread body; both fail with the drain removed) and `test_draining_a_connection_is_bounded`. No vector: this is transport behaviour. The brief has a "Drain before closing" rule. |
| CodeRabbit (on `fafc96d`) | A percent-encoded secret in an error field would not be scrubbed | Answered, no change to `src/`. Every hidden value consists only of RFC 3986 unreserved characters: the verifier and the state are base64url, and the API mints codes with `token_urlsafe`. Their percent-encoded form is the raw form, which is matched. The API never percent-encodes an error: its 400 is the fixed `invalid_grant`, and FastAPI's 422 echoes raw JSON, which is scrubbed after parsing. Pinned by `test_every_secret_is_written_the_same_way_percent_encoded`. |
| .NET | "Cannot be relayed" is too absolute | Reworded in the README, the brief, the docstrings, the CHANGELOG and the manifest's capability description. The claim is now: a link or code sent to someone on another computer delivers nothing to the sender. A forwarded callback port or another user of the same computer can still complete a sign-in (AUDIT.md). |

**Vectors and digest:**

- `browser-login-vectors.json` has 119 cases.
  - The first head had 98: the review round added 8 and this round 13.
  - The 98 original cases still record identical results.
- The file's sha256 is `b0c73f808c4f26328c27dd4d04eebfbbc3e7c0c81b8d63a666f63737d0259e73`.
- The final candidate reference digest is `6dfb3bb31ac7590591febef1c4d8372984ca6cdad4700381f869db30c38452df`.
  - `reference_history` ends `57c7e71f…, 6dfb3bb3…`.
  - The intermediate candidates `49744ee385bf…`, `50af6731e276…`, `0bb293e23686…` and `1374f68fee6c…` were never published and are not kept.

**Verification:**

- Python 3.12, `python -m pytest -q --cov=thalovant` with `THALOVANT_CONFORMANCE_OUT`: 1621 passed, 1 skipped. Total coverage is 90%; `native_auth.py` 100%, `_loopback.py` 98% (the drain's defensive error returns). The 106 cases recorded before this round still record identical results.
- Python 3.10 at CI's floors (`aiohttp==3.11.0`, `cryptography==48.0.1`, `THALOVANT_MINIMUM_VERSIONS=1`): 1574 passed, 1 skipped.
- Python 3.14: 1621 passed, 1 skipped. `mkdocs build --strict` passes. The live config fetch, URL build and `invalid_grant` exchange against `https://api.thalovant.com` pass on the final code.
- `mypy`, `ruff`, `scripts/check-sdk-parity.py` and `scripts/generate-sdk-conformance.py --check` pass, and `--snapshot` digests to the final candidate.
- Each of the seven new rules was reverted in turn, and every revert failed a test: port 0, the broken escape, the request-layer origin, the host check, the numeric-label check, the label pattern and the drain.

### Transparency Report

- **AI Model:** Claude Opus 5.5 (Claude Code agent).
- **Actions Taken:**
  - Checked each consumer finding against the reference, and every `_send`/`_request` caller before guarding the request layer.
  - Wrote the fixes, tests and vectors.
  - Mutation-checked the new rules.
  - Re-ran the suites and the gate.
  - Updated the brief, the docs and the records.
- **Oversight:** Done at the request of the browser sign-in train's lead, who relays the final digest to the six ports. The merge stays with the lead, after the consumers.

## 2026-11-08: CodeRabbit review of #113 (browser sign-in)

CodeRabbit left nine threads on #113. Eight are fixed, with tests. One is answered without a change.

| # | Thread | Outcome |
| :--- | :--- | :--- |
| 1 | `docs/browser-login-porting.md`: the Go rune slice can panic | Fixed. The Go line bounds the slice by its length. Docs only. |
| 2 | `_loopback.py`: HEAD answers carry a body | Fixed. `response_bytes(head=True)` sends headers only. `Content-Length` is what a GET would carry. |
| 3 | `_loopback.py`: the tab reports failure at 60 s while the exchange may still succeed | Fixed. The tab has no deadline of its own and waits until the sign-in ends. The exchange's HTTP timeout and `close()` bound that wait. |
| 4 | `control.py`: session credentials on the config and token requests | Not changed. `auth=False` means "no SDK credential", as for device login. A caller's own session header goes only to this API's origin, and neither route authenticates with it. Stripping it would make browser sign-in unlike device login and the other SDKs, and aiohttp cannot do it per request. |
| 5 | `control.py`: `device_name=""` sends the hostname | Fixed. Only `None` gets the default. An empty name is left out of the URL, and `interactive_login` sends device login no `client_name`. |
| 6 | `control.py`: a callback `error` can repeat a secret | Fixed. `classify_request` keeps only RFC 6749's error codes (`OAUTH_ERRORS`). |
| 7 | `control.py`: truncation leaves a secret prefix | Fixed. `_redacted_response` scrubs the answer before `_api_error` builds the message. `_scrub` makes one pass, longest value first, and never edits inside `[redacted]`. |
| 8 | `control.py`: a transport error keeps the request body in `__context__` | Fixed. `_without_secrets` always builds a new error, raised outside the handler: no cause, no context. |
| 9 | `native_auth.py`: the token endpoint can leave the API origin (Major) | Fixed. A colon anywhere in `token_endpoint` makes the configuration unusable. `_exchange_browser_code` also refuses a resolved URL off the API's origin. |

**Behaviour that changed for the consumers** (`docs/browser-login-porting.md`, "What changed since 49744ee385bf"):

- the token-endpoint colon rule and the origin check;
- the RFC 6749 error allow-list;
- the empty `device_name`;
- a `HEAD` without a body;
- the tab's wait;
- redaction before the message is built, and a new error with no context.

**Vectors and digest:**

- `browser-login-vectors.json` grows from 98 to 106 cases:
  - `config`: 2 more;
  - `callbacks`: 2 more;
  - `sign_ins`: 3 more;
  - `chooser`: 1 more.
- The vectors file's sha256 changes from `9058adf2ad30fd8b7f255882ce718865170d0d4b84d36f8fbfa23bde51d1651e` to `deac6fb8d4f5e999194a8dd47777278921035cf806ab509790de8874a08e77c5`.
- The candidate reference digest changes from `49744ee385bfce57439dadbef1e20e6116f72a6817649843adba7a450d2fc56b` (never published, so removed from `reference_history`) to `50af6731e276caf72d0eac51681466579f4ce9fff2596714035663c2693f4c9c`, itself superseded by the final revision above.

**Verification:**

- Python 3.12, `python -m pytest -q --cov=thalovant` with `THALOVANT_CONFORMANCE_OUT`: 1599 passed, 1 skipped (1579 before the review, plus 20 new). Coverage is 90% in total, and 100% for `_loopback.py` and `native_auth.py`. The 98 original browser-login cases record identical results; 8 are new.
- Python 3.10 at CI's floors (`aiohttp==3.11.0`, `cryptography==48.0.1`, `THALOVANT_MINIMUM_VERSIONS=1`): 1552 passed, 1 skipped.
- Python 3.14: 1599 passed, 1 skipped. `mkdocs build --strict`, `python -m build` and `twine check` pass.
- `mypy` and `ruff` pass. `scripts/check-sdk-parity.py` verifies the reference, and `--snapshot` digests to the new candidate.
- Mutation check: each of the ten review fixes was reverted in turn, and every revert failed at least one test.
- Live check against `https://api.thalovant.com`, now that API #501 is deployed:
  - `GET /v1/auth/native/config` answers 200 with exactly the contract's six members, and `NativeSignInConfig.from_dict` accepts them.
  - The authorization URL built on a bound loopback port has the contract's parameters in order, and `https://dash.thalovant.com/authorize?...` answers 200 HTML.
  - `POST /v1/auth/native/token` with a made-up code answers `ThalovantAPIError` 400, code `None`, detail `invalid_grant`, with no secret in the message and no token kept.
  - No sign-in was completed; that needs a person in the browser.

### Transparency Report

- **AI Model:** Claude Opus 5.5 (Claude Code agent).
- **Actions Taken:**
  - Read the nine threads.
  - Confirmed each finding against the code, and the API's rate-limit middleware for thread 4.
  - Wrote the fixes, the tests and the new vector cases.
  - Mutation-checked the fixes, re-ran the suites, the gate and the live API checks.
  - Answered and resolved every thread.
- **Oversight:** Done at the request of the browser sign-in train's lead. The merge stays with the lead, after the consumers.

## 2026-11-08: Browser sign-in (0.11.0)

The owner's goal is that a sign-in can be approved only by whoever started it, with no friction. A device code can be relayed to somebody else. With a loopback redirect, a link or code sent to someone on another computer delivers nothing to the sender, because the browser that approves delivers the code to its own computer. A forwarded port or another user of the same computer is not covered. thalovant-api #501 adds `GET /v1/auth/native/config` and the `thalovant-sdk` client on `http://127.0.0.1:<port>/callback`. This SDK is the reference the six other SDKs and MCP port from. The contract is `browser-sign-in-SPEC.md` from the lead.

**Changed:**

- `src/thalovant/control.py`:
  - On both control-plane classes: `browser_login()` and `interactive_login()`.
  - Helpers: `_native_sign_in_config`, `_browser_login`, `_exchange_browser_code`, `_native_token_request`, `_present_browser_login`, `_open_browser_quietly` and `_without_secrets`.
  - `LoginMethod` and `DEFAULT_DEVICE_LOGIN_TIMEOUT`.
  - `complete_native_sign_in` now builds its body with `_native_token_request`. Its behaviour is unchanged.
- `src/thalovant/native_auth.py`: `browser_authorization_url`, `loopback_redirect_uri`, `new_state` (now also used by `begin_native_sign_in`, unchanged at 24 bytes), `NativeSignInConfig`, `can_open_browser`, `default_device_name`, and the constants.
- New `src/thalovant/_loopback.py`: `LoopbackListener`, `classify_request` and `response_bytes`.
- `src/thalovant/__init__.py`: the exports.
- The version: 0.11.0.
- `contracts/sdk-parity.json`:
  - The new `browser-login` capability, with `device-login`'s scope matrix and embedded-c's caller-owned networking reason.
  - The reviewed reference snapshot.
  - The candidate digest appended to `reference_history`.
- `contracts/conformance/browser-login-vectors.json` (new, 98 cases).
- `contracts/conformance-results.json`: the reference's results for those cases. The existing records are byte-identical.
- New tests: `tests/test_browser_login_vectors.py` and `tests/test_browser_login.py`.
- Docs:
  - `docs/browser-login-porting.md` (new).
  - The README's sign-in section and quick start.
  - `docs/api-reference.md`, `docs/index.md` and `docs/quickstart.md`.
- Records: the CHANGELOG under 0.11.0, AGENTS.md, QUICK_FACTS.md, FAQ.md, AUDIT.md and SUGGESTIONS.md.

**Decisions the porters inherit** (all in `docs/browser-login-porting.md`):

- **Return type.** `browser_login` returns what the one-call device login returns: the raw token answer, so `ai_disclosure` survives.
- **Errors.** The device-login denied and expired types are reused; there are no new error types.
- **Configuration.** It is strict, and anything unusable is an error with no status. `auto` then uses device login. An explicit `browser_login()` raises a config 404 rather than switching method.
- **The tab.** It is answered after the exchange, so the page is true. Five headers go with every listener answer.
- **Callbacks.** `error` wins over `code`. A right-state callback without exactly one code fails the sign-in.
- **Scopes and device name.** Empty scope strings are dropped. `device_name` is cut at 120 code points.
- **Environment.** A variable is set only when it is non-empty.
- **Exchange errors.** They are redacted and raised outside their handler, so neither `__cause__` nor `__context__` holds the original.
- **CLI.** It gains no `login` command, because it has nowhere to keep a token (SUGGESTIONS.md).

**Reference digest:** `57c7e71f6456344877b34bb3093399f813c7a21fde3ae14f48c8b3fa04be43b9` (current) to `49744ee385bfce57439dadbef1e20e6116f72a6817649843adba7a450d2fc56b` (candidate at the first head; superseded by `50af6731e276...` after the review, above). Consumers accept both, merge and publish first; this PR merges last.

**Verification:**

- Baseline, on `main` 44b6e2b with `python -m pytest -q --cov=thalovant` on Python 3.12: 1397 passed, 1 skipped, total coverage 90%.
- Python 3.12, `python -m pytest -q --cov=thalovant` with `THALOVANT_CONFORMANCE_OUT`: 1579 passed, 1 skipped.
  - Total coverage is 90% (90.4% against 90.0%).
  - `control.py` went from 92% to 93%.
  - `native_auth.py` and `_loopback.py` are at 100%.
- Python 3.10 at CI's floors (`aiohttp==3.11.0`, `cryptography==48.0.1`, `THALOVANT_MINIMUM_VERSIONS=1`): 1532 passed, 1 skipped. `tests/test_sdk_parity_contract.py` skips itself without `tomllib`.
- Python 3.14: 1579 passed, 1 skipped.
- Lint, types and the parity gate:
  - `python -m mypy` (strict) and `python -m ruff check src tests scripts` pass.
  - `python scripts/check-sdk-parity.py` reports "SDK parity reference verified".
  - `--snapshot` digests to the candidate above.
  - `scripts/generate-sdk-conformance.py --check` passes.
- Packaging and docs:
  - `python -m build` builds 0.11.0, and `twine check` passes both distributions.
  - `mkdocs build --strict` passes.
- The vectors:
  - The RFC 7636 challenge and two more were checked with `openssl dgst -sha256`.
  - The encoded device name was checked with Node's `encodeURIComponent` (plus `!'()*`).
- Mutations: 14 hand mutations of the new code, of which 13 failed the new tests. The fourteenth replaced the token answer's shape check with `_accept_token({})`, which raises the same error with no status, so it is equivalent.
- Not run: Windows and macOS (CI is `ubuntu-latest` only), the whole-workspace gate (`--workspace`), which needs the consumers' acceptances, and a sign-in against a live API, because #501 is not deployed yet.

### Transparency Report

- **AI Model:** Claude Opus 5.5 (Claude Code agent).
- **Actions Taken:**
  - Read the contract, the device-login implementation, the API's #501 branch (`app/routes/auth_native.py`, `app/auth/native_clients.py`) and the consent page's parser (thalovant-frontend `src/utils/native-authorization.ts`).
  - Wrote the implementation, the vectors (inputs by hand, expectations computed by the reference and cross-checked independently), the tests, the porting brief and the records.
  - Ran the suites, the gate, the build, the docs build and the mutations.
- **Oversight:** Done for the lead of the cross-SDK browser sign-in train, under the owner's goal above. The lead reviews and merges; this agent does not merge, tag or release.

## 2026-11-08: CodeRabbit review-body items on merged PRs #86 and #90

Two review-body items ("outside diff range" comments, which are not threads) had no answer. Each was checked against `main` bd4061f. The ten items on #19, #38, #44, #53, #59, #60 and #78 that the 2026-11-03 sweeps answered were checked again on the same commit, and each fix and test they cite is still in place.

| Old PR | Item | Outcome |
| :--- | :--- | :--- |
| #86 | `scripts/check-sdk-parity.py`: reject non-object capability entries before the conformance comparison | Still valid; fixed here. A `null`, list, string or number entry raised `AttributeError` in `validate_consumer` (a known capability) or `compare_conformance` (one the reference does not know yet), and `check()` catches neither, so a whole-workspace run stopped at the first malformed consumer with a traceback. The new `acceptance_entries()` checks the manifest, `capabilities`, each entry and its `reason`, `implementation`, `tests` and `vectors` (and that every path and hash in them is a string), plus `reference_digests` (a string there was searched as text), and raises the gate's usual `ValueError`. `file_hash()` checks its argument's type before joining it to the checkout path. |
| #90 | `intents.py`: include `listed_in` in `HubIntentInventory.as_dict()` | Already fixed in f8688da (#105, 0.9.7): `as_dict()` carries `"listed_in": list(self.listed_in)`. Covered by `tests/test_intents.py::test_the_serialised_inventory_says_which_language_it_listed_in`. |

**Changed:** `scripts/check-sdk-parity.py` and `tests/test_sdk_parity_contract.py`. Nothing under `src/`, so the parity reference digest does not move and `auto-release.yml` finds no release path.

**Verification:**

- `python -m pytest -q`: 1397 passed, 1 skipped (1376 before, plus 21 new). `ruff check src tests scripts` and `mypy` pass.
- The 21 new tests fail against the script on `main` (an uncaught `AttributeError` or `TypeError`, or the string `reference_digests` passing) and pass with the fix. Five of them come from CodeRabbit's review of this change: a path or hash that is not a string, and `file_hash()` given a number, `None` or a list.
- `scripts/check-sdk-parity.py` verifies the reference, and `--workspace ... --consumer thalovant-node-sdk` verifies the Node consumer. All eight consumer manifests on `main` were read: every entry and field already has the shape the gate now requires, so no consumer changes outcome.

### Transparency Report

- **AI Model:** Claude Opus 5.5 (Claude Code agent).
- **Actions Taken:**
  - Read every review-body item on the nine PRs and checked each against current code.
  - Reproduced the #86 crash against a copy of the Node consumer.
  - Wrote the shape check and its tests.
  - Answered #86 and #90 on the old PRs.
- **Oversight:** The work was done under the platform owner's instruction to close out every CodeRabbit finding. Hosted CI gates the merge. No release was cut.

## 2026-11-06: the listing review and the store's licensing refusal, in the reference docs

thalovant-api's launch data-protection declaration (`.changes/api-impact-launch-data-protection.yaml`, 2026-09-28) added `listing_review_status`, `listing_reviewed_at`, `listing_reviewed_by` and `listing_review_note` to the hub resource, `unavailable_reason` and `installable` to the marketplace entry, and the HTTP 409 `skill_unavailable_licensing` refusal to both skill-install routes. The SDK hands hubs and catalog entries back as the API's own mappings, so every field already reaches a caller unchanged, and a refusal already surfaces as `ThalovantAPIError` with its `code`; what was missing was any word of them in `docs/api-reference.md`. The entries for `get_hub`, `list_marketplace_skills`, `install_runtime_group_skill` and `install_hub_skill` now say what the fields and the refusal mean.

**Changed:** `docs/api-reference.md` only. Nothing under `src/`: the docstrings of the same four methods can say the same when the next functional release touches `control.py`, because any `src/` change since the latest tag makes `auto-release.yml` cut a patch release, and a release for prose alone is not worth a version. The parity reference digest does not move.

**Verification:** `python scripts/check-sdk-parity.py --workspace ..` verifies the reference and every consumer.

**Not done here, by the later declarations' own reading:** the consumer-law billing calls (`withdrawals/me`, `cancellations/me`, `contracts`), `legal.versions()` and `auth.accept_terms()`, which `api-impact-launch-consumer-law.yaml` and `api-impact-launch-catalogue.yaml` asked for as follow-ups. `api-impact-billing-contract-country.yaml` (2026-09-29) and `api-impact-account-age-band.yaml` (2026-10-20) since record those routes as browser and dashboard actions no SDK wraps; the owner's decision closes or reopens them. The `ai_disclosure` string on `DeviceTokenResponse`, `NativeTokenResponse` and the identify payloads is the one launch field this SDK still drops (`ApiToken.from_dict` keeps five members); carrying it is a reference change every consumer re-reviews, so it waits for a round of its own.

### Transparency Report

- **AI Model:** Claude Fable 5.1 (Claude Code agent).
- **Actions Taken:** Audited the SDKs and the MCP against thalovant-api's impact declarations; wrote the four reference entries and this note; ran the parity gate; opened the pull request.
- **Oversight:** Run on the repository owner's request to bring the SDKs and MCP up to date with the platform's features; the pull request goes through the normal CI gates, and its merge waits for the owner.

## 2026-11-03: CodeRabbit review-body items on merged PRs #38, #53, #59 and #60

Four more review-body items were never answered. They were "outside the diff" comments, written as quoted blocks that the first sweep's matcher missed. Each was checked against `main` ced77a4f. All four were fixed before their PR merged.

| Old PR | Item | Outcome |
| :--- | :--- | :--- |
| #38 | `transport.py`: require HTTPS before the HTTP transport sends anything (CWE-319) | Fixed in #38's own squash (43f7e66). `_preflight` (`src/thalovant/_hive.py` 1392-1399) refuses any endpoint that is not `https://` before the first request. Covered by `tests/test_client.py::test_http_transport_refuses_a_cleartext_endpoint`. |
| #53 | `control.py`: drop every normalized spelling of the legacy crypto key (CWE-532) | Fixed in #53's own squash (b47584f) with `_normalize_secret_key` (`control.py` 1906-1910). The test covered only `cryptoKey` and `crypto_key`, so this PR adds `Crypto-Key`, `CRYPTO_KEY` and `cryptokey` to `test_create_client_identity_drops_a_callers_legacy_crypto_key`. With the old two-key `pop` the test now fails on those three spellings. |
| #59 | `control.py`: keep `status_code` on device sign-in and redirect errors | Fixed in #59's own squash (ed2acef). Covered by `tests/test_config_concurrency.py::test_device_sign_in_errors_keep_their_http_status` and by the 302/307 cases of `::test_only_revision_conflicts_are_retried`. |
| #60 | `control.py`: deep-copy the `merge=False` payload before dispatch | Fixed in #60's own squash (b2b0122): `control.py` 1391-1393. Covered by `tests/test_config_concurrency.py::test_replacement_snapshots_nested_values_before_transport_dispatch`. |

**Changed:** `tests/test_control.py`, one test extended. There is no `src/` change, so the parity reference digest does not move, and `auto-release.yml` finds no release path.

**Verification:** the extended test passes on the branch. With `control.py` reverted locally to the two-key `pop`, it fails with `a legacy crypto key spelt ['Crypto-Key', 'CRYPTO_KEY', 'cryptokey'] reached /v1/clients`.

### Transparency Report

- **AI Model:** Claude Opus 5.5 (Claude Code agent).
- **Actions Taken:**
  - Read each item and checked it against current code.
  - Found the fixing commit and test for each.
  - Extended the one test that did not pin the normalization.
  - Posted one comment per old PR.
- **Oversight:** The work was done under the platform owner's instruction to handle every CodeRabbit comment. Hosted CI and the CodeRabbit review gate the merge. No release was cut.

## 2026-11-03: CodeRabbit review-body items on merged PRs #19, #44 and #78

Six review-body items (nitpick and duplicate comments, which are not threads) were never answered on three merged PRs. Each was checked against `main` ced77a4f.

| Old PR | Item | Outcome |
| :--- | :--- | :--- |
| #19 | `tests/test_client.py`: MQTT coverage for query redaction | Already covered since b47584f (#53): `tests/test_noise_lifecycle.py::test_mqtt_callback_failure_diagnostics_redact_authorization_queries` (connect and subscribe failures, health and connection info) and `::test_mqtt_wait_timeout_reports_the_phase_without_credentials` (subscription and handshake timeouts). |
| #19 | `control.py`: normalize key names before the secret denylist | Already fixed in b47584f (#53): `_normalize_secret_key`. Covered by the parametrized test at `tests/test_control.py:1492` (`apikey`, `Crypto_Key`, `INITIAL-IDENTIFY-TOKEN`, ...). |
| #19 | `tests/test_control.py`: two test details | The `next(...)` half landed in b47584f (#53). The other half is done here: `_bootstrap_mqtt_result` now asserts `result.identity.mqtt is not None` before reading the MQTT password. |
| #44 | `_noise_runtime.py`: domain error for a corrupt pin store | Already fixed in a87614b (#45): `_validated_noise_pins`. Covered by `tests/test_noise_store.py::test_malformed_pin_state_raises_domain_error_and_preserves_file`. |
| #44 | `transport.py`: keep `ThalovantTimeoutError` on HTTP connect | Already fixed in a87614b (#45). Covered by `tests/test_noise_transports.py::test_https_handshake_deadline_preserves_timeout_and_releases_admission`. |
| #78 | `native_auth.py`: bind `code_from` to the redirect URI | Already fixed before #78 merged (b9c7c30). `NativeSignIn.code_from` compares scheme, host and path with `redirect_uri`. Covered by `tests/test_native_auth.py::test_a_callback_arriving_somewhere_else_is_refused`. |

**Changed:** one line in `tests/test_control.py`. There is no `src/` change, so the parity reference digest does not move, and `auto-release.yml` finds no release path.

**Verification:** `python -m pytest -q` passes on the branch. This change only narrows a type in a test helper and changes no behaviour, so there is no revert-fails test for it.

### Transparency Report

- **AI Model:** Claude Opus 5.5 (Claude Code agent).
- **Actions Taken:**
  - Read each review-body item and checked it against current code.
  - Found the fixing commits and tests for five of them.
  - Applied the remaining one-line test change.
  - Posted one comment per old PR listing the outcome of each item.
- **Oversight:** The work was done under the platform owner's instruction to handle every CodeRabbit comment. Hosted CI and the CodeRabbit review gate the merge. No release was cut.

## 2026-11-03 — Chat apps (0.10.0)

**What changed:**

- `src/thalovant/chat_apps.py` (new): the typed models of the chat apps routes (`ChatAppConnector`, `BridgeNetworks`, `BridgeAllowance`, `Bridge`, `BridgeStatus`, `BridgeHold`, `BridgeChatList`, `BridgeTestResult`, `BridgeAvatar` ...), the value sets (`BridgeStatusReason`, `BridgePhase`, `BridgeHoldReason` ...; unknown values kept as sent), `SecretValue`, and the request-body builders.
- `src/thalovant/control.py`: twelve methods on `AsyncThalovantControlPlane` and `ThalovantControlPlane` for the owner routes under `/v1/bridges` (`list_chat_app_connectors`, `get_bridge_networks`, `list_bridges`, `get_bridge`, `create_bridge`, `update_bridge`, `replace_bridge_token`, `replace_bridge_secrets`, `list_bridge_chats`, `send_bridge_test_message`, `get_bridge_avatar`, `delete_bridge`). The senders can read a bounded binary body (`max_bytes`), for the avatar. Staff routes (`/v1/admin/chat-apps`) are not covered, as no other admin route is.
- `src/thalovant/errors.py`: `ThalovantAPIError.fields`.
- `contracts/sdk-parity.json`: a `chat-apps` capability (required for Python, Node, Go, Rust and MCP; not applicable to Kotlin, Swift and .NET, whose absence the API's impact records already state, and to embedded C), and the new reference digest `57c7e71f6456`.
- Docs: `docs/guides/chat-apps.md`, `docs/reference/chat-apps.md`, `docs/api-reference.md`, README, CHANGELOG. Version 0.10.0.

**Why:** the platform owner asked that the SDKs and the MCP server support chat apps, live in the API since 2026-11-03.

**Review (CodeRabbit on #108):** fixed: `SecretValue` equality survives a lone surrogate; a mapping `allowed` entry with a blank id is refused locally like a blank string; a `SecretValue` nested anywhere in `settings` is refused locally; the requests-style sender streams the avatar and stops at `MAX_BRIDGE_AVATAR_BYTES`; `ThalovantAPIError(fields="name")` is one name; README, guide and quick facts examples define `hub_id`, guard an empty chat list and show the optional defaults. Declined: refusing an empty `allowed` locally (the API's 422 `bridge_allowed_required` is the contract and every port sends it through). The reference digest moved from `1e56099da5db` to `57c7e71f6456` with these fixes.

**Verification:**

- `python -m pytest -q`: 1376 passed, 1 skipped (50 new in `tests/test_chat_apps.py`, including a real aiohttp server for the avatar cap and `If-Match`).
- `mypy` and `ruff check src tests scripts` clean; `python -m build` builds 0.10.0; `mkdocs build --strict` passes.
- `scripts/check-sdk-parity.py` verifies the reference; with the workspace, every consumer is one reference behind until it records `57c7e71f6456` (expected during the rollout).
- `scripts/generate-sdk-conformance.py --check` passes.
- Every field and value the models declare was checked against the API's OpenAPI document of the deployed release.

### Transparency Report

- **AI Model:** Claude Opus 5.5 (claude-opus-5-5), as a Claude Code agent.
- **Actions Taken:** read the API's schemas and routes; wrote the module, the methods, the tests and the docs; updated the parity contract; coordinated the Node, Go, Rust and MCP ports.
- **Oversight:** automated tests, hosted CI and the CodeRabbit review gate the merge; the platform owner's coordinating agent decides when it merges and releases.

## 2026-11-03: CodeRabbit follow-ups on merged PRs #81, #83 and #94

Ten CodeRabbit review threads were still unresolved on three merged PRs. Each was checked against `main` 51069339 rather than taken on trust.

| Old PR | Thread | Outcome |
| :--- | :--- | :--- |
| #94 | `_hive.py`: keep and log fire-and-forget tasks | Already fixed in 402e27d (#96): `_loop.spawn`. Tests in `tests/test_background_tasks.py`. |
| #94 | `_wire.py`: bound decompression | Already fixed in 402e27d (#96): `MAX_INFLATED`, `_inflate`. Tests in `tests/test_wire.py`. |
| #94 | `_yaml.py`: wrap reader failures | Already fixed in 402e27d (#96): `safe_load`. Test: `test_every_reader_failure_is_a_yaml_error`. |
| #94 | `_yaml.py`: apostrophe in a plain scalar | Already fixed in 402e27d (#96): `_opens_quote`, `_quote_end`. Test: `SAMPLES` in `tests/test_yaml_reader.py`. |
| #94 | `errors.py`: `ThalovantAuthError` docstring | Already fixed in 402e27d (#96). |
| #94 | `home.py`: bound a synchronous handler | Already fixed in 402e27d (#96): `_HandlerThreads`. Tests in `tests/test_background_tasks.py`. |
| #83 | parity checker: a substring is not execution evidence | Already fixed in 22d0551 (#84) by `names_vector` and in 2bfe44a (#85) by `compare_conformance`. |
| #83 | `client.py`: bound aliases per group | Fixed in 22d0551 (#84). **No test until now.** Test added in this change. |
| #83 | `client.py`: late carry under the returned id | Fixed in 22d0551 (#84). **No test until now.** Test added in this change. |
| #81 | `transport.py`: dispatch binary subscribers off the receive loop | Done for WSS and HTTPS since 0.9.0 (215ac7d, #94), through the FIFO `CallbackThread`. MQTT and custom transports still dispatch inline by design. Recorded in [AUDIT.md](AUDIT.md). |

**Changed:** `tests/test_conversation_continuity.py` gains two tests:

- `test_one_conversation_keeps_a_bounded_number_of_aliases`
- `test_a_late_handled_event_files_the_carry_under_the_id_the_reply_returned`

`AUDIT.md` and this file are new. No `src/` file changes. The parity reference digest, which covers `src/thalovant/*.py`, does not move, and `auto-release.yml` has no relevant path to release on.

**Review follow-up on #107:** CodeRabbit's two review-body items are applied.

- The alias test also asserts that the inherited alias right behind the newest one survives.
- The late-handled fixture now waits on a release event set after `ask()` returns, instead of a fixed sleep, so the post-completion path is always the one exercised.
- The new fixture methods have docstrings.

**Verification:**

- Each new test was run against `main` with its fix reverted locally, and failed:
  - removing `del keys[aliases:]` gives a 33-name group against a cap of 8;
  - dropping the `returned_session_id` alias means the follow-up sends no `converse_handlers`.
- With the fix restored, the full suite passes: `python -m pytest -q` gives 1326 passed and 1 skipped.
- `ruff check src tests scripts` and `mypy` are clean.
- `scripts/check-sdk-parity.py` prints "SDK parity reference verified".
- `scripts/generate-sdk-conformance.py --check` passes.

### Transparency Report

- **AI Model:** Claude Opus 5.5 (Claude Code agent).
- **Actions Taken:**
  - Read each unresolved CodeRabbit thread in full and checked it against current code.
  - Found the fixing commits and their tests.
  - Wrote the two missing regression tests, and proved that each fails with its fix reverted.
  - Wrote `AUDIT.md` and this report.
  - Replied on and resolved the old threads.
- **Oversight:**
  - The work was done under the platform owner's instruction to handle every CodeRabbit comment.
  - Hosted CI and the CodeRabbit review on the follow-up PR gate the merge.
  - No release was cut and no version was bumped.

**Managed hub recovery.** Exercise the default wait, explicit timeouts and unrelated progress with tests/test_ask_windows.py.
