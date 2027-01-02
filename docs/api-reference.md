# API Reference

This is a concise reference for the public SDK surface. For generated API docs,
open the reference pages under **Generated Reference** in the navigation.

## Clients

### `ThalovantClient`

Synchronous client.

Constructors:

- `ThalovantClient(identity, **options)`
- `ThalovantClient.from_identity_file(path, **options)`
- `ThalovantClient.from_env(**options)`

Options: `useragent`, `connect_timeout`, `handshake_timeout`, `send_timeout`,
`reply_settle_seconds`, `empty_reply_wait_seconds`, `auto_reconnect`,
`reconnect_attempts`, `protocol`, `transport`, `noise_state_dir`,
`hub_session_id` (see below), and three for the security of the link, explained
in [Cleartext links and certificates](cleartext-and-tls.md):

- `allow_cleartext` (default `False`): allow a `ws://` hub that is not on this
  computer. The access key then travels unencrypted.
- `ca_file` (default `None`): a PEM bundle to check the hub's certificate against,
  for a private CA.
- `self_signed` (default `False`): no certificate check at all, with a warning at
  each connection. Last resort.

#### A lasting hub session id

A hub sends what it has to say later, such as a reminder, to the connection that
asked for it, by that connection's name. The name holds the `useragent` and a
session id. By default every WebSocket or HTTPS connection takes a new session id
(MQTT: one for each transport object), so after a reconnect the reminder has
nowhere to go. A device that stays on one hub gives its own id and keeps it for
life, with a `useragent` that never changes:

```python
client = ThalovantClient(identity, useragent="kitchen-speaker", hub_session_id=saved_id)
```

- Set `useragent` too. The default one carries the SDK version, so the next
  upgrade would change the name.
- Make it once, for example `f"kitchen-{uuid.uuid4().hex}"`, and save it. It is
  1 to 128 ASCII letters, digits, dots, hyphens or underscores, not `default`.
- Give it to one running client only. The hub renames a second connection that
  asks for a name in use, so a one-off command beside a running service takes
  none.
- It does not queue anything: what falls due while the device is not connected is
  dropped.
- When a WebSocket link dies without either end saying so, the hub can take about
  a minute to notice. A client that is back sooner is renamed for as long as that
  connection lasts. What was set under the plain name does not reach it, and is
  dropped if it falls due then; what is set on the renamed connection arrives
  while it lasts and not after it. The next connection after that minute has the
  plain name again.
- An answer that outlives its `ask()` now reaches the next connection's
  subscribers, where before it was lost.
- Treat the id like the identity file. Someone with the same credentials who
  knows it can take the name while your device is away and receive what is sent
  to it. Do not copy it to a second device.
- A transport you build yourself takes it as `session_id=`.

Common methods:

- `connect()`
- `close()` / `disconnect()`
- `healthcheck() -> ThalovantHealth`: connects if needed and waits for the hub's verdict on a new link (750 ms after an XX handshake on a silent WebSocket hub, longer only while a refusal is being delivered, else nothing). A link that looks up but could not be confirmed has `ok` false and says so in `last_error`. Raises `ThalovantClientKeyRejectedError` or `ThalovantHubRefusedError` when the hub refused the link; any other drop is in the snapshot (`ok` false).
- `doctor() -> ThalovantDoctorReport`: its `connect` check fails on a link the hub refused, with the refusal as the detail.
- `ask(text, timeout=12.0, lang="en-us", context=None, session_id=None, request_id=None, stt_lang=None, pipeline=None, location=None) -> ThalovantReply`
- `send_utterance(text, lang="en-us", context=None, session_id=None, request_id=None)`
- `send_action(payload, title=None, lang="en-us", context=None, session_id=None, request_id=None)`
- `send_code(value, kind="code", label=None, lang="en-us", context=None, session_id=None, request_id=None)`
- `conversation(session_id=None, lang="en-us", context=None) -> ThalovantConversation`
- `on(event_name, handler, context=None, session_id=None, request_id=None, predicate=None) -> ThalovantSubscription`
- `wait_for_event(event_name, timeout=12.0, predicate=None, context=None, session_id=None, request_id=None) -> ThalovantEvent`
- `listen(event_name, timeout=None, max_events=None, predicate=None, context=None, session_id=None, request_id=None)`
- `emit(event_type, data=None, context=None)`
- `intents(languages=None, timeout=5.0, describe=True, fallback=True) -> HubIntentInventory`

`emit`, `reply`, `send_utterance`, `send_action`, `send_code`, `propagate`,
`escalate` and `broadcast` wait for no answer. They return once the message is
written and the hub holds the session, and raise `ThalovantClientKeyRejectedError`
or `ThalovantHubRefusedError` when the hub refused it. They do not say what the
hub did with the message. See [Client](reference/client.md).

`ask()` takes three hints a hub reads, merged into `context` by
`request_context()`: `stt_lang`, the language a recogniser decided on, which
ovos-core reads before `request_lang` and `detected_lang`; `pipeline`, the
intent stages to run in order, under `session`; and `location`, what
`build_location()` returns, at the request level where it outranks the hub's
own configured place. Embedded skill sounds (`mycroft.audio.queue`) are
collected for the request and returned in order with the speech in
`reply.media_events`; they arrive within the settle window, so a client that
plays them wants `reply_settle_seconds` above zero.
- `list_intents(lang=None, timeout=5.0, include_definitions=False) -> list[IntentRegistration]`
- `describe_intent(skill_id, intent_name, lang=None, timeout=5.0) -> list[IntentDefinition]`

`intents()` reads the hub runtime's intent manifest over this session: every
intent each skill registered, per language, with the sentences a person says
to reach it as the skill's locale files wrote them, `{slot}` placeholders
included. No control-plane credential is involved. The hub's connection must
be allowed to publish `ovos.intent.list`; `ovos.intent.describe` is needed only
when the client actually has to ask for definitions, which is when they were
requested (`describe=True`, the default) *and* the runtime did not attach them
to the listing itself. A runtime that honours `include_definitions` answers in
one round trip per language and no describe is ever sent. A refusal of
`ovos.intent.list` raises `ThalovantPolicyDeniedError` naming the type, or with
`fallback=True` (the default) falls back to the engines' own manifests, which
carry names and no language, and marks the result `source="engine-manifests"`
with `denied=("ovos.intent.list",)`. A hub that never answers the query takes
the same road: a connection allowed to publish it still gets nothing from a
runtime that does not implement it, and the caller cannot tell that from a
refusal. With `fallback=False`, silence raises `ThalovantTimeoutError`, as
does a hub whose engines say nothing either.

A language the hub never loaded is listed in one the hub did. With
`nearest=True` (the default), a language whose listing has no sentences is
asked again in its usual form (`en-CA` -> `en-US`). If that still has none,
`ovos.intent.list` is asked once with no `lang`. That listing names every
language the hub loaded, and the inventory takes the closest one: the same
language in another region first, then the hub's own language, then the one
with the most sentences. `listed_in` records the tag each requested language
was listed under, so a caller can say "these are in English". The hub still
answers a person speaking a language it did not load, in its own language.

`fallbacks` names the skills that take whatever nothing else matched. It is
read from `ovos.skills.list` (skills whose capabilities include `fallback`,
in the hub's default session), which the connection must be allowed to
publish. `fallbacks_known=False` means the hub could not say. Fallbacks carry
no priority (`priority=None`), because no runtime serves one.

## Control Plane

### `ThalovantControlPlane`

Authenticated helper for the Thalovant API.

Methods:

- `login(email, password, scope=None, otp_code=None, recovery_code=None)`
- `interactive_login(method="auto", scopes=None, device_name=None, open_browser=True, timeout=None)`
- `browser_login(scopes=None, device_name=None, open_browser=True, timeout=300.0, prompt=None)`
- `login_with_browser(scopes=None, client_name=None, open_browser=True, prompt=None, timeout=900.0)`
- `list_hubs(limit=100, cursor=None, owner_id=None)`
- `list_public_hubs(limit=24, cursor=None)`
- `get_hub(hub_id)` — the hub resource. A public hub's listing review travels
  on it: `listing_review_status` (`unreviewed`, `pending`, `approved` or
  `rejected`), `listing_reviewed_at`, `listing_reviewed_by` and
  `listing_review_note`. A hub made public waits in `pending` until an
  administrator approves it, and `list_public_hubs` lists approved hubs only.
- `get_public_hub(hub_ref)`
- `get_operation(operation_id)`
- `create_client(payload, idempotency_key=None)`
- `create_client_identity(hub, name, site_id=None, spec=None, owner_id=None, active=True, preferred_protocols=("wss", "https", "mqtt"))`

Hub provisioning:

- `create_hub(payload, idempotency_key=None)`
- `update_hub(hub_id, payload, etag=...)`
- `delete_hub(hub_id, etag=...)`
- `release_hub(hub_id, channel=None, mode=None, version=None, images=None, reason=None)`
- `set_hub_rating(hub_id, rating)`
- `clear_hub_rating(hub_id)`
- `get_hub_runtime_capabilities(hub_id)`

Skill discovery:

- `list_marketplace_skills(owner_id=None, include_inactive=False, force_refresh=False)`
- `list_runtime_group_marketplace(runtime_group_id, refresh_inventory=False)`
- `list_runtime_group_inventory(runtime_group_id, refresh=False)`

Runtime groups and skills:

- `list_runtime_groups(owner_id=None)`
- `get_runtime_group(runtime_group_id)`
- `create_runtime_group(payload)`
- `update_runtime_group(runtime_group_id, payload)`
- `get_runtime_group_config(runtime_group_id)`
- `update_runtime_group_config(runtime_group_id, config, *, personas=None, merge=True)`
- `release_runtime_group(runtime_group_id, channel=None, mode=None, version=None, images=None, reason=None)`
- `delete_runtime_group(runtime_group_id)`
- `install_runtime_group_skill(runtime_group_id, skill_id, marketplace_skill_id=None, source_type="catalog", source_ref=None, version_pin=None, active=True)`
- `uninstall_runtime_group_skill(runtime_group_id, skill_id)`

Skills on one hub:

- `list_hub_skills(hub_id)`
- `install_hub_skill(hub_id, skill, version="latest", wait=False, timeout=120.0)`
- `update_hub_skill(hub_id, skill, version=..., wait=False, timeout=120.0)`
- `remove_hub_skill(hub_id, skill, wait=False, timeout=120.0)`

MFA-enabled accounts must pass a TOTP `otp_code` or a one-time `recovery_code`
to `login(...)`; without one the API rejects the login with `mfa_required`.

`interactive_login` signs a person in the best way the machine allows. With
`method="auto"` (the default) it uses `browser_login` when the machine can show
a browser and the API offers browser sign-in, and `login_with_browser` (device
login) otherwise. `thalovant.native_auth.can_open_browser()` decides the first
part:

- never with `CI`, `SSH_CONNECTION` or `SSH_TTY` set;
- otherwise always on macOS and Windows;
- elsewhere only with `DISPLAY` or `WAYLAND_DISPLAY` set.

A variable counts only when it has a value. The second part is whether
`GET /v1/auth/native/config` answers with something usable; a 404 means an
older API.

`method="browser"` or `method="device"` forces one. Once the browser has been
opened, the browser sign-in's outcome stands and no device login follows.
`device_name` becomes the device login's `client_name`. `timeout=None` means
300 seconds for the browser and 900 for a device login. It returns the token
answer, as both methods do.

`browser_login` is the authorization code grant with PKCE on a loopback
redirect (RFC 7636 S256, RFC 8252):

1. It reads the dashboard's consent page and the token path from
   `GET /v1/auth/native/config`.
2. It binds `127.0.0.1` on a port the system picks.
3. It prints `Opening your browser to sign in to Thalovant. If it does not
   open, visit:` followed by the URL, and opens the browser at
   `{authorization_endpoint}?response_type=code&client_id=thalovant-sdk&redirect_uri=http%3A%2F%2F127.0.0.1%3A<port>%2Fcallback&code_challenge=…&code_challenge_method=S256&state=…&scope=…&device_name=…`.
   Pass `prompt` (a callable receiving the URL) to show it yourself, or
   `open_browser=False` to only print it.
4. It waits for the browser to come back to `/callback`.
5. It exchanges the code with `POST /v1/auth/native/token`, sending `code`,
   `code_verifier`, `client_id` and `redirect_uri`.

How it handles what comes back:

- **Other requests.** The listener answers only `GET /callback`; anything else
  is a 404.
- **Another sign-in's state.** A callback with a missing or wrong `state` is a
  400, and the wait goes on.
- **The accepted callback.** The first callback with the right state ends the
  listening. Its tab gets `Signed in to Thalovant. You can close this tab.` or
  `Sign-in was not completed.` once the sign-in has ended.
- **The token.** It is stored like a device login's: `access_token` and
  `token_id` are set, and `revoke_api_token()` revokes it the same way.
- **Errors.**
  - Denied in the browser raises `ThalovantDeviceLoginDenied`.
  - No answer within `timeout` seconds (default 300) raises
    `ThalovantDeviceLoginExpired`.
  - A refused exchange raises `ThalovantAPIError` with status 400 and
    `detail` `invalid_grant`.
  - An API without browser sign-in raises `ThalovantAPIError` with status 404.

  The code, the verifier, the state and the token never appear in an error.
  An API URL that is neither https nor loopback is refused before anything is
  sent. `scopes` left out (or empty) asks for the API's default, `hubs:read
  clients:write`. `device_name=None` defaults to
  `thalovant-python-sdk on <hostname>`, and an empty `device_name` sends none.
  Either way it is at most 120 characters. The code is only ever exchanged on
  the API's own origin.

`thalovant.native_auth` has the pieces, each checked against
`contracts/conformance/browser-login-vectors.json`:

- `browser_authorization_url(...)`
- `loopback_redirect_uri(port)`
- `new_state()`
- `NativeSignInConfig.from_dict(...)`
- `can_open_browser(environ=None, platform=None)`
- `default_device_name()`
- the constants `SDK_CLIENT_ID` and `DEFAULT_BROWSER_LOGIN_TIMEOUT`

`login_with_browser` signs in accounts that have no password (for example
Google sign-in) with an RFC 8628-style device flow. It requests a device
authorization from `/v1/auth/device/authorize` (`scopes` defaults server-side
to `["hubs:read", "clients:write"]`; `client_name` labels the token), prints
`To sign in, visit <verification_uri> and enter the code <user_code>`, and,
when `open_browser` is true, also tries to open the browser at
`verification_uri_complete` (failures to open a browser are ignored). Pass a
`prompt` callable to present the authorization payload yourself instead of the
default print, for example in a GUI. The SDK then polls
`/v1/auth/device/token` at the server-provided interval, adding five seconds
whenever the API answers `slow_down`, until the request is approved. A denied
or expired request raises `ThalovantAPIError`; waiting longer than `timeout`
seconds (default 900) raises `ThalovantTimeoutError`.

On approval `login_with_browser` returns the token payload and stores its
`access_token` on the client exactly like `login(...)`. The token is a
durable, scoped, revocable API token: it appears in the dashboard's API token
list (the payload's `token_id` identifies it, `scopes` and `expires_at`
describe it) and can be revoked there at any time.

`get_operation` returns a typed `OperationResource` whose `status` field is the
`OperationStatus` literal: `requested`, `committed`, `applied`, `ready`,
`failed`, or `timed_out`.

#### Hub provisioning

Every provisioning method below needs a paid plan and a token with the
`hubs:write` scope, except where noted. Both gates surface as
`ThalovantAPIError`: HTTP 402 `API access requires a paid plan.` for the plan
gate, HTTP 403 `Insufficient scopes` for the scope gate. All of them return the
API's JSON body as a `dict`, except `delete_hub`, `delete_runtime_group`, and
`uninstall_runtime_group_skill`, which return `None`.

The scope is checked **before** the plan, so a token lacking `hubs:write` never
reaches the 402. Because free-plan API tokens can only be minted with
`hubs:read`, `clients:read`, and `clients:write`, a free-plan API token can
never carry `hubs:write` and so never sees the 402 at all — every provisioning
call fails with HTTP 403. The 402 is reachable from a dashboard session token
(whose scopes are not plan-capped) or from an API token minted on a paid plan
and kept after a downgrade, since existing tokens retain their scopes.

`hubs:read` implies `hubs:inspect` and `hubs:preview`, so the inspection reads
below work on a free-plan API token.

Payload arguments accept the API's snake_case field names and their camelCase
spellings, which are converted before the request is sent.

- `create_hub(payload, idempotency_key=None)` — `POST /v1/hubs`, HTTP 201.
  `payload` requires `name` and `spec`; `slug`, `namespace`,
  `runtime_group_id`, `domain`, `active`, `visibility`, `capacity_profile`,
  and `owner_id` are optional. `spec` is schema-validated and **requires a
  non-empty `version` string** — omitting it fails with HTTP 422
  `Schema validation failed`, it is not defaulted. An `Idempotency-Key` header
  is always sent. Retain and reuse the same `idempotency_key` on the first
  call and every retry to retrieve the original hub. Omitting the key
  generates a new one per call and can create duplicate hubs after a timeout.
- `update_hub(hub_id, payload, etag=...)` — `PATCH /v1/hubs/{hub_id}`. The
  route enforces optimistic locking, so `etag` is required and sent as
  `If-Match`; a stale or missing value fails with HTTP 412 `ETag mismatch` and
  changes nothing. Read the hub again with `get_hub` and retry with the fresh
  `etag`. The prior read is mandatory and must be a **body** read: the
  validator exists only as the `etag` field of the hub resource, and the API
  emits **no `ETag` response header**.
  `slug`, `active`, `visibility`, `capacity_profile`, `runtime_group_id`, and
  `spec` are patchable; `is_locked` is admin-only. `name`, `namespace`, and
  `domain` are **immutable after creation**: a *different* value fails with
  HTTP 400 `<Field> cannot be changed after hub creation`, while a value equal
  to the stored one (or `None`) is accepted and dropped from the patch. Send
  only the fields you mean to change instead of round-tripping a whole hub
  resource. The SDK forwards these fields rather than refusing them locally —
  it cannot know the stored values without another read, and refusing them
  would reject patches the API accepts. A *changed* `spec.image` or
  `spec.previewBridge.image` follows the same platform-image rule as
  `release_hub`; sending the stored image back unchanged is always accepted.
- `delete_hub(hub_id, etag=...)` — `DELETE /v1/hubs/{hub_id}`, HTTP 204. Also
  requires `etag` as `If-Match`, from the same body field. Deletes the hub's
  clients and ACLs with it.
- `release_hub(hub_id, ...)` — `POST /v1/hubs/{hub_id}/release`. Applies a
  release policy and returns the updated hub. Omitted options fall back to the
  workspace release policy; passing `images` implies `custom` mode unless
  `mode` is given. Unless you are a platform administrator, each image must be
  one the platform releases: a catalog pin of the stable or alpha channel, the
  hub's current, recommended or release-policy image, the platform's default
  image, or any tag or digest of `ghcr.io/thalovant/hivemind-listener` for
  `listener`; `preview_bridge` takes only those listed images. Anything else
  fails with HTTP 403 `platform_image_required`, whose `problem` names what
  each refused key may be instead. Platform administrators may pass any image.
- `set_hub_rating(hub_id, rating)` / `clear_hub_rating(hub_id)` —
  `PUT`/`DELETE /v1/hubs/{hub_id}/rating`, both returning the updated hub.
  These need the `hubs:write` scope but **no paid plan**. Only public hubs can
  be rated, and owners cannot rate their own hub.
- `get_hub_runtime_capabilities(hub_id)` —
  `GET /v1/hubs/{hub_id}/runtime-capabilities`. Needs the `hubs:inspect` scope
  instead of `hubs:write`, and no paid plan. Returns skills, intents, and a
  `counts` summary. **Branch on the envelope's `source`**: `ovos-runtime` is a
  live reading from a connected client (the only one the API caches), while
  `ovos-runtime-unavailable` and `ovos-runtime-timeout` mean no client
  answered and the API fell back to the hub's runtime group snapshot — its
  desired skills merged with the last observed inventory — and still returned
  HTTP 200 with **stale** data. HTTP 409 comes back only when that fallback
  has nothing to serve either: the hub is attached to no runtime group, or the
  group has no desired and no observed skills. The route is rate limited per
  caller and hub; HTTP 429 carries a `Retry-After` header in seconds.

#### Runtime groups and skills

- `list_runtime_groups(owner_id=None)` and `get_runtime_group(runtime_group_id)`
  — `GET /v1/runtime-groups[/{id}]`. Read-only, needing only `hubs:read`.
  `owner_id` is **enforced**: a non-admin passing another tenant's id gets HTTP
  403 `Ownership required` (members of that tenant are allowed). This differs
  from `list_marketplace_skills`, whose `owner_id` is silently overridden for
  non-admins. An admin omitting `owner_id` lists every tenant's groups.
- `create_runtime_group(payload)` — `POST /v1/runtime-groups`, HTTP 201.
  `payload` requires `name`; `description`, `environment`, `owner_id`, and
  `clone_from_default` are optional. `clone_from_default` seeds the new group
  from the workspace default.
- `update_runtime_group(runtime_group_id, payload)` —
  `PATCH /v1/runtime-groups/{id}`, taking `name`, `description`, and a `spec`
  patch of `replicas` and container `resources`. No `If-Match` is used.
- `get_runtime_group_config(runtime_group_id)` (needs only `hubs:read`) and
  `update_runtime_group_config(runtime_group_id, config, *, personas=None, merge=True)` —
  `GET`/conditional `PUT /v1/runtime-groups/{id}/config`. The helper merges
  `config` into the latest snapshot and sends its `revision` as `expected_revision`.
  A 412 conflict triggers a fresh read and merge of the original caller delta,
  up to three write attempts. Other failures, including network failures, are
  not retried. Older APIs without revisions or conditional PUT fail without a
  write. `merge=False` uses legacy unconditional PATCH replacement and requires
  coordinating writers. Lists are replaced; `personas` is replaced only when passed.
  HTTP failures expose `ThalovantAPIError.status_code`, `code`, `detail`
  and `problem`.
- `release_runtime_group(runtime_group_id, ...)` —
  `POST /v1/runtime-groups/{id}/release`, with the same options and the same
  platform-image rule as `release_hub`. For `core`, any tag or digest of
  `ghcr.io/thalovant/ovos-core` is also accepted; `bus` takes only the listed
  images.
- `delete_runtime_group(runtime_group_id)` — `DELETE /v1/runtime-groups/{id}`,
  HTTP 204. The API answers HTTP 409 for the default group and for a group
  that still has hubs attached.
- `install_runtime_group_skill(runtime_group_id, skill_id, ...)` —
  `POST /v1/runtime-groups/{id}/skills`, HTTP **200** (not 201): the route
  upserts, so installing a skill that is already present updates that entry in
  place. `source_type` is a **free-form string of 1–32 characters, not an
  enum**; only two values are interpreted specially. The default `"catalog"`
  resolves the skill against the marketplace and fails with HTTP 404
  `Marketplace skill not found.`; `"git"` requires `source_ref` to be a valid
  repository URL (HTTP 422 otherwise). Any other value is lower-cased,
  stripped, and stored as given, with `source_ref` defaulting to `skill_id`.
  A deactivated catalog entry answers HTTP 409, and so does a store skill the
  platform does not install for licensing reasons: HTTP 409
  `skill_unavailable_licensing` with `reason: licensing` (YouTube, YouTube
  Music, Spotify, SoundCloud and Bandcamp, whose terms do not allow a hosted
  assistant to play their content). No plan, scope or version lifts it;
  `list_marketplace_skills` announces it per skill as `unavailable_reason` and
  `installable`.

  Two distinct HTTP 402s exist on this route: the plan-level API gate
  (`API access requires a paid plan.`) and a per-skill marketplace check
  (`This skill requires paid marketplace access for the tenant plan.`) that
  fires when the catalog entry's `access_tier` is `paid` and the tenant plan
  lacks marketplace access. A paid plan clears the first and can still fail the
  second, so read `installable` / `purchase_required` from
  `list_runtime_group_marketplace` before installing.
- `uninstall_runtime_group_skill(runtime_group_id, skill_id)` —
  `DELETE /v1/runtime-groups/{id}/skills/{skill_id}`, HTTP 204.

#### Skills on one hub

These four methods manage the skills **one hub** carries, independently of
its runtime group. A hub can start with no skills at all. `hub_id` is the hub
id; the authenticated hub routes do not accept slugs, and hub-restricted
tokens are honoured. Every path and type they depend on lives in one block
near the top of `thalovant/control.py`.

- `list_hub_skills(hub_id)` — `GET /v1/hubs/{hub_id}/skills`, needing
  `hubs:inspect` (`hubs:read` implies it). Returns a `HubSkillList`:
  `hub_id`, `runtime_group_id`, `observed_at`, `source`, `operator_phase`,
  `operator_message`, and `data`, a list of `HubSkill` rows (`skill`,
  `title`, `marketplace_skill_id`, `package_name`, `source_type`,
  `install_source`, `version`, `version_pin`, `installed_version`,
  `observed_version`, `previous_version`, `latest_version`,
  `available_version`, `update_available`, `changelog`, `active`, `state`,
  `operator_phase`, `operator_message`, `operator_last_error`,
  `last_transition_at`). `state` is a `HubSkillState`: `pending`,
  `installed`, `failed`, `removing`, `drifted`, `quarantined`, or
  `unmanaged`; a change in progress shows as `pending`. Iterating the listing
  goes over `data`; an empty hub is an empty `data`.
- `install_hub_skill(hub_id, skill, version="latest", wait=False, timeout=120.0)`
  — `POST /v1/hubs/{hub_id}/skills` with `{"skill", "version"}`, HTTP 202.
  `version` is `"latest"` or an exact `x.y.z`. Installing a skill the hub
  already carries at another version performs an update; the same version
  answers HTTP 409 `skill_version_already_installed`. HTTP 404
  `hub_without_runtime_group` when the hub has no runtime group yet (a plain
  404 for an unknown hub), HTTP 422 for an unresolvable `"latest"` or an
  invalid version, and HTTP 409 `skill_unavailable_licensing` (`reason:
  licensing`) for a store skill the platform does not install because its
  service's terms do not allow a hosted assistant to play its content (YouTube,
  YouTube Music, Spotify, SoundCloud, Bandcamp); `list_marketplace_skills`
  announces that per skill as `unavailable_reason` and `installable`.
- `update_hub_skill(hub_id, skill, version=..., wait=False, timeout=120.0)` —
  `PATCH /v1/hubs/{hub_id}/skills/{skill}` with `{"version"}`, HTTP 202.
  `version` is required.
- `remove_hub_skill(hub_id, skill, wait=False, timeout=120.0)` —
  `DELETE /v1/hubs/{hub_id}/skills/{skill}`, HTTP 202; a plain 404 when the
  skill is not installed.

The three writes return a `HubSkillOperation` (`operation_id`, `hub_id`,
`runtime_group_id`, `skill`, `version`, `previous_version`, `state`,
`operation`); `version` is `None` on a removal. Without `wait` the `state` is
what the API accepted: `installing`, `updating`, or `removing`, and
`operation` is `None`; poll `get_operation(result.operation_id)` yourself.
With `wait=True` the SDK polls that operation every two seconds until it is
terminal: `ready` converges to `installed` (install and update) or `removed`
(remove), with the final `OperationResource` in `operation`; `failed` or
`timed_out` raises `ThalovantAPIError` carrying the operation's
`error_message`; running past `timeout` seconds raises
`ThalovantTimeoutError`. The hub applies the change live, typically within
about fifteen seconds, without a restart.

Failed requests are RFC 7807 problem bodies; the root `code` is appended to
the `ThalovantAPIError` message after the detail, for example
`HTTP 409: Skill version already installed. (skill_version_already_installed)`.

The writes need a paid plan and `hubs:write`; as everywhere on the
provisioning routes the scope is checked first, so a free-plan API token sees
HTTP 403, never 402.

#### Skill discovery

None of the discovery reads are paid-gated — a free-plan token can browse the
catalog and inspect a runtime group before upgrading; only the install behind
`install_runtime_group_skill` needs a paid plan. All three return the API's JSON
body as a `dict`, and omit query parameters that are `None`, blank, or `False`.

- `list_marketplace_skills(owner_id=None, include_inactive=False, force_refresh=False)`
  — `GET /v1/marketplace/skills`, scope `hubs:read`, **no paid plan**. Returns
  `{"data": [...]}` with the global catalog plus the caller's tenant entries.
  Each entry carries the install inputs (`skill_id`, `source_type`,
  `source_ref`, `package_name`, `compatibility`, `config_schema`,
  `secret_schema`) and the presentation and access fields (`title`, `summary`,
  `category`, `tags`, `verified`, `support_level`, `access_tier`,
  `billing_sku`, `rating_average`, `is_active`), and whether the store will
  install the entry at all: `installable`, with `unavailable_reason`
  (`licensing` for the media skills whose terms do not allow hosted playback)
  when it will not; installing such a skill answers HTTP 409
  `skill_unavailable_licensing`, and `GET /v1/public/skills` leaves it out.
  `owner_id` and
  `include_inactive` apply to admin tokens only — the API **silently** scopes a
  non-admin caller to their own tenant and to active entries regardless of what
  is sent, rather than raising (contrast `list_runtime_groups`, which answers
  HTTP 403). `force_refresh=True` re-syncs the global catalog from source
  before answering.
- `list_runtime_group_marketplace(runtime_group_id, refresh_inventory=False)` —
  `GET /v1/runtime-groups/{id}/marketplace`, scope `hubs:inspect`, **no paid
  plan**. Resolves the catalog against one runtime group: every entry adds the
  group's desired state (`active`, `version_pin`, `source_type`), the observed
  state (`observed_source`, `observed_at`, `adapt_intents`,
  `padatious_intents`, `total_intents`), operator fields
  (`operator_phase`, `operator_message`, `operator_last_error`,
  `operator_retry_count`), and the plan verdict (`purchase_required`,
  `installable`, `access_message`). The envelope carries `runtime_group_id`,
  `observed_at`, `source`, `operator_phase`, and `operator_message`.
  `refresh_inventory=True` forces a live operator read instead of the cached
  snapshot.

  `data` is catalog-driven — the catalog unioned with the group's desired and
  observed skills — so it stays populated even when nothing is reporting.
  `source` describes only the *observation*, so an empty-sounding `source` does
  not imply an empty `data`. On a default (non-refreshing) read `source` is
  `runtime-group-cache`, `runtime-group-cache-empty` (unique to this route), or
  `ovos-runtime-operator` when the operator's published status differed from
  the stored snapshot and the API re-synced while serving.
  `ovos-runtime-operator-pending` appears here **only** with
  `refresh_inventory=True`.
- `list_runtime_group_inventory(runtime_group_id, refresh=False)` —
  `GET /v1/runtime-groups/{id}/inventory`, scope `hubs:inspect`, **no paid
  plan**. Reports what the group is observed running, not what could be
  installed: each entry has `skill_id`, `version`, `source`, `active`,
  `adapt_intents`, `padatious_intents`, `total_intents`, and `observed_at`.
  The envelope's `source` names the provenance —
  `ovos-runtime-operator`, `runtime-group-cache`, or
  `ovos-runtime-operator-pending`, never `runtime-group-cache-empty`.
  `refresh=True` forces a live operator read; the API also refreshes on its own
  when it holds no cached snapshot. When nothing is reporting this route
  returns an empty `data` list with `source="ovos-runtime-operator-pending"`
  rather than failing.

Both group-scoped reads answer HTTP 404 for an unknown runtime group and HTTP
403 `Ownership required` when the caller neither owns the group nor is an
admin.

`create_client_identity` generates client secrets locally, sends them once to
the API, and returns `BootstrapIdentityResult.identity`. API responses may
contain only Vault-backed secret references on normal resources. One-time
identity responses include MQTT broker credentials on `identity.mqtt` when the
hub exposes MQTT.

### Intercom

Announce-only text spoken aloud on a hub's speakers (see the
[Intercom guide](guides/intercom.md)). **Not a certified safety system.** The names say
`announce` and `intercom_*` because the HiveMind mesh already has an `intercom` frame.
Reads need `intercom:read`, `announce` needs `intercom:send` (which implies `intercom:read`, so
`wait=True`, which polls `get_announcement`, needs no more), an **urgent** announcement (and so every
`repeat`) needs `intercom:urgent` in addition to `intercom:send`, and changing settings or a
speaker needs `hubs:write`. The API does not store the text (a keyed hash and the length only). Pass a fresh
`idempotency_key` (a `uuid4`) per announcement: the same key replays the stored result
(`Idempotency-Replayed: true`), never sends again, and a replayed `failed` announcement stays
`failed`. With `wait=True` a poll can fail after the announcement was accepted: call again with
the same key and `wait=False` to get the stored announcement and its id from the POST alone.

- `get_intercom_settings(hub_id) -> IntercomSettings` — `GET /v1/hubs/{id}/intercom/settings`: `enabled`, `plan_allowed`, `unavailable_reason` (`platform`, `plan`, `kid_hub`, `public_hub`; `platform` = the platform's own switch is off and wins over the others).
- `set_intercom_settings(hub_id, enabled) -> IntercomSettings` — `PUT .../settings`.
- `list_intercom_speakers(hub_id) -> IntercomSpeakerList` — `GET .../speakers`: each `IntercomSpeaker` has `kind`, `can_play` (effective; false for a connection that cannot play speech: listed, never receives) and the list has `policy_synced` and `unavailable_reason`.
- `update_intercom_speaker(hub_id, client_id, *, receive=UNSET, room=UNSET, groups=UNSET, dnd=UNSET) -> IntercomSpeaker` — `PATCH .../speakers/{client_id}`; only what is passed is sent, `room=None` clears it; only these four fields exist; `dnd` enabled needs quiet hours with a valid IANA `timezone` and `start != end`; the answer's `policy_synced` is `False` while the hub may hold an out-of-date consent map.
- `announce(hub_id, text, targets, *, priority="normal", repeat=None, lang=None, idempotency_key=None, wait=False, wait_timeout=None, poll_interval=2.0) -> Announcement` — `POST .../announce` (`Idempotency-Key` only when given).
  The request never times out in under 25 s (`INTERCOM_ANNOUNCE_MIN_TIMEOUT`): the API waits up to 10 s for the hub.
- `get_announcement(hub_id, announcement_id) -> Announcement`, `list_announcements(hub_id, *, limit=None, cursor=None) -> AnnouncementList` — newest first.
- `cancel_announcement(hub_id, announcement_id) -> Announcement` — `POST .../announcements/{id}/cancel` (`intercom:send`): status `cancelled`, `hub_confirmed` (`False` when the hub could not confirm); only while `sending`, else 409 `not_cancellable`.

Hub, client and announcement ids are refused with `ValueError` before any request when they
are `.`, `..`, empty, or hold `/`, `?`, `#`, a backslash or a control character.

Errors: `ThalovantIntercomDisabledError`, `ThalovantHubUnreachableError` (502; the text may
or may not have been spoken; `announcement_id` names the recorded `failed` announcement: read
it before sending again, and use a new key, because the same key replays the failed record),
`ThalovantNotCancellableError` (409 `not_cancellable`), `ThalovantRateLimitedError`,
`ThalovantPlanError` (HTTP 402, or 403 with `plan_limit`), and the final API's codes (constants in
`IntercomProblemCode`): `ThalovantUrgentScopeRequiredError` (403 `urgent_scope_required`),
`ThalovantUrgentBusyError` (429 `intercom_urgent_busy`, `scope`), `ThalovantSkillNotInstalledError`
(409), `ThalovantNotASpeakerError` (422 `not_a_speaker`, `kind`, `not_speakers`),
`ThalovantReservedNameError`, `ThalovantHubLockedError`, `ThalovantImpersonationNotAllowedError`,
`ThalovantTooManyTargetsError` (`matched`), `ThalovantIntercomUnavailableError` (`reason`),
`ThalovantIntercomPlatformDisabledError`, `ThalovantIntercomNotConfiguredError`,
`ThalovantManagedClientError`; `ThalovantNotCancellableError.announcement_status`.
An `Announcement` has `replayed` (true when the answer is the stored one for an
`idempotency_key`: the `Idempotency-Replayed: true` header) and each delivery a `detail` code.
The text is checked first with the API's rule (NFC, 1-280, no `<` `>`, control, bidi/format
characters or lone surrogates); targets hold at most 50 names of at most 64 characters.

### Chat apps

A hub can answer in Telegram, Discord, Matrix, Mattermost or Twitch through a
bridge (see the [Chat apps guide](guides/chat-apps.md)). Reads need
`hubs:read`; writes and `list_bridge_chats` need `hubs:write`. Credentials are
taken as `SecretValue` (or plain strings) and never printed.

- `list_chat_app_connectors() -> list[ChatAppConnector]` — `GET /v1/bridges/connectors`.
- `get_bridge_networks(hub_id=None) -> BridgeNetworks` — `GET /v1/bridges/networks`: `networks` offered and the owner's `allowance` (`limit`, `used`, `remaining`, `can_create`; Free allows none).
- `list_bridges(hub_id=None, *, owner_id=None, limit=None) -> list[Bridge]` — `GET /v1/bridges`, at most 500, no cursor.
- `get_bridge(bridge_id) -> Bridge`.
- `create_bridge(hub_id, connector, *, token=None, secrets=None, settings=None) -> Bridge` — `token` or `secrets`, never both.
- `update_bridge(bridge_id, *, allowed=None, require_mention=None, session_scope=None, paused=None, settings=None, etag=None) -> Bridge` — only what is passed is sent; `etag` becomes `If-Match`.
- `replace_bridge_token(bridge_id, token)`, `replace_bridge_secrets(bridge_id, secrets) -> Bridge`.
- `list_bridge_chats(bridge_id) -> BridgeChatList` — `manual_entry` when ids are typed.
- `send_bridge_test_message(bridge_id, chat_id) -> BridgeTestResult`.
- `get_bridge_avatar(bridge_id) -> BridgeAvatar` — the picture's bytes and `content_type`.
- `delete_bridge(bridge_id) -> None`.

`Bridge.status.reason` is one of `Setup`, `Starting`, `Connected`, `Paused`,
`Unavailable`, `TokenMissing`, `TokenRejected`; `Bridge.hold.reason` is
`plan_limit` or `account_suspended`. Values the SDK does not know yet are kept
as sent.

### `AsyncThalovantClient`

Async wrapper for asyncio applications. It mirrors the synchronous client with
`async` methods where the operation can block.

## Conversations

### `ThalovantConversation`

Created with `client.conversation(...)`.

Methods:

- `ask(...)`
- `send_utterance(...)`
- `send_action(...)`
- `send_code(...)`
- `emit(...)`
- `on(...)`
- `wait_for_event(...)`
- `listen(...)`

The conversation owns a stable `session_id` and default `lang`.

### `AsyncThalovantConversation`

Created with `async_client.conversation(...)`. It mirrors the synchronous
conversation with async methods.

## Agents

### `ThalovantAgent`

Long-running synchronous runner.

Constructors:

- `ThalovantAgent(identity, **client_options)`
- `ThalovantAgent.from_identity_file(path, **client_options)`
- `ThalovantAgent.from_env(**client_options)`

Methods:

- `on(event_name, handler=None)`
- `on_speak(handler=None)`
- `run_forever(poll_interval=0.25)`
- `stop()`
- `close()`
- `ask(...)`
- `send_utterance(...)`
- `conversation(...)`

Use `agent.on(event_name)` as a decorator before `run_forever`.

### `AsyncThalovantAgent`

Asyncio runner with async `run_forever`, `ask`, `send_utterance`, and `close`.

## Data Models

### `ThalovantEvent`

Fields:

- `name`
- `data`
- `context`
- `raw`

Helpers:

- `text`
- `display_text`
- `utterances`
- `session_id`
- `site_id`
- `request_id`
- `lang`
- `is_failure`
- `is_policy_denied`
- `is_audio` / `has_audio`
- `audio_bytes(max_bytes=4 MiB)` — an embedded skill sound, decoded from its hexadecimal `binary_data`; `ValueError` for an event without a clip, one that is not hexadecimal, or one over the limit
- `matches_context(...)`
- `as_dict()`
- `rich_media`
- `display_items(max_text_chars=None)`

### `HubIntentInventory`

What a hub can be asked, from `ThalovantClient.intents()`.

- `languages: tuple[str, ...]` — the languages asked for
- `skills: tuple[HubSkillIntents, ...]` — each with `skill_id`, `intents`, `languages`
- `intents: tuple[HubIntent, ...]` — every intent across skills
- `source: str` — `intent-manifest` (sentences per language) or `engine-manifests` (names only)
- `denied: tuple[str, ...]` — the query the hub refused when `source` is the fallback
- `has_phrases: bool`
- `as_dict() -> dict`

A `HubIntent` has `skill_id`, `name`, `id` (`skill_id:name`), `engine`
(`padatious` or `adapt`), `enabled`, `phrases: dict[str, tuple[str, ...]]` keyed
by language, `phrases_for(lang)` (by the matcher the rest of OVOS uses, so `fr`
finds `fr-FR`), `languages`, and `examples(lang=None, limit=2)`, best first: whole
sentences before prefixes waiting for an entity, sentences before patterns with a
slot, the fullest phrasing first. `examples(..., speakable=True, slots=...)` renders
each pattern as a sentence a person could say (see `speakable()`);
`examples(..., sentence=True)` also sets it the way a person reads it, capitalised
and closed with the mark the language's rules give it (see `thalovant.listing`).

`IntentRegistration` is one row of the manifest (`skill_id`, `intent_name`,
`lang`, `method`, `enabled`, `session_id`, optional `definition`).
`IntentDefinition` is one registration as the skill made it (`skill_id`,
`intent_name`, `lang`, `method`, `samples`, `raw`).

### `ThalovantReply`

Fields and helpers:

- `text`
- `display_text`
- `utterances`
- `handled`
- `ok`
- `claimed` — whether a skill claimed the utterance rather than a fallback catching it; False for a failed or unhandled reply, True on a hub that stamps no pipeline ids
- Metadata IDs include nonempty strings only; malformed stamps are ignored. Claim status is advisory and does not authenticate a peer.
- `pipeline_ids` — the pipeline stages the hub stamped on the reply (`context["pipeline_id"]`), in order, once each
- `skill_ids` — the skills whose messages make up the reply, in order, once each
- `session_id`
- `request_id`
- `events`
- `failure_event`
- `lang` — the language the hub answered in, from the first event that names one
- `media_events` — speech and embedded skill sounds, in the order the hub sent them
- `has_audio`
- `dropped_media` — skill sounds over the clip or reply budget, left out of `events`
- `as_dict()`
- `display_items(max_text_chars=None)`

### `ThalovantDisplayItem`

UI-friendly output item:

- `kind`
- `text`
- `data`
- `title`
- `payload`
- `url`
- `silent`
- `as_dict()`

## Context Helpers

- `build_client_context(...)`
- `build_location(city, region, country, latitude, longitude, timezone) -> dict | None`
- `request_context(context, stt_lang=None, pipeline=None, location=None) -> dict | None`
- `speakable(pattern, slots=None, lang=None) -> str`
- `as_sentence(text, lang=None) -> str`

## Listing helpers (`thalovant.listing`)

Everything that turns a registered pattern into something a person reads is
in `thalovant.listing`, and nothing in it knows a word of any language: what
makes a phrase a question, which endings mean a prefix waiting for an entity,
what a slot reads as and which marks close a sentence all come from the
[`thalovant-languages`](https://github.com/thalovant/thalovant-languages)
package (`pip install thalovant[listing]`), one file per language, found with
`ovos_spec_tools.language` so `fr-CA` reads the French file. A language
nothing describes gets no rule at all rather than another language's, and
so does a client without the package: its phrases print capitalised and bare.

- `available() -> bool` — whether the language data is installed
- `language_data(lang) -> dict`
- `slot_examples(lang) -> dict[str, str]`
- `rank(phrases, lang) -> tuple[str, ...]` — the order worth showing them in
- `dangling(text, lang) -> bool`, `asks(text, lang) -> bool`
- `as_sentence(text, lang=None) -> str`
- `sentence_ends() -> str`

`build_client_context` builds generic user/auth/device/channel/platform
metadata for web, mobile, kiosk, service, and enterprise clients.
`build_location` is where the caller is, in the shape the hub's skills read:
`None` without a city, and a zero or out-of-range coordinate is left out.
`request_context` merges the per-request hints `ask()` takes into a context.

### `ThalovantHealth`

Transport health snapshot:

- `connected`
- `handshake_complete`
- `transport_alive`
- `last_error`
- `ok`
- `as_dict()`

### `ThalovantDoctorReport`

Diagnostic report:

- `identity`
- `checks`
- `ok`
- `as_dict()`
- `format()`

## Event Constants

- `EVENT_RECOGNIZER_LOOP_UTTERANCE`
- `EVENT_SPEAK`
- `EVENT_UTTERANCE_HANDLED`
- `EVENT_INTENT_FAILURE`
- `EVENT_POLICY_DENIED`
- `EVENT_AUDIO_QUEUE`

## Exceptions

- `ThalovantError`
- `ThalovantAPIError`: a failed control-plane request. `status_code` is the
  HTTP status; `problem` is the whole error body as a `dict` when it is a JSON
  object; `code` is its machine-readable code and `detail` its whole
  sentence, exactly as sent (the body's `detail`, else its `message`, which
  is where the intercom refusals put it). The message is a bounded display
  line and never repeats a value the body echoed back from the request. On
  an intercom route, `problem` keeps no `input` or `ctx` member at any depth:
  they could repeat the words a person wrote. `retry_after_seconds` is how
  long the API asked the caller to wait, from the body or from the
  `Retry-After` or `RateLimit-Reset` header. A structured refusal
  keeps its fields in `problem`: `refused_images`, `allowed_images` and
  `allowed_repositories` for `platform_image_required`; `resource`, `limit`,
  `used` and `plan` for `plan_limit`. `fields` names what a refusal is
  about (the settings or secrets of a chat app refusal), never their values.
- `ThalovantIdentityError`
- `ThalovantConnectionError`
- `ThalovantTimeoutError`
- `ThalovantNoReplyError`
- `ThalovantRuntimeError`
- `ThalovantUnsupportedProtocolError`

## Speakable Example Ranking

`HubIntent.examples(speakable=True)` preserves the original patterns' complete-phrase priority before applying `limit`. Rendering slots does not promote a slot-based pattern above a complete phrase. If multiple patterns render to the same sentence, a complete source phrase gives that sentence complete-phrase priority.
