# CLI

The `thalovant` command is intended for quick smoke tests, operational checks,
and debugging identities outside application code.

## Identity

Pass an identity file:

```bash
thalovant --identity _identity.json doctor
```

Or use environment variables:

```bash
export THALOVANT_ACCESS_KEY=...
export THALOVANT_PASSWORD=...
export THALOVANT_CRYPTO_KEY=...
export THALOVANT_SITE_ID=...
export THALOVANT_HUB_HTTP_HOST=https://hub.example.com
export THALOVANT_HUB_HTTP_PORT=443

thalovant doctor
```

You can override host or port without editing the identity file:

```bash
thalovant --identity _identity.json --host https://hub.example.com --port 443 health
```

Two options go before the command, like `--identity`:

- `--ca-file ca.pem` checks the hub's certificate against your own CA.
- `--allow-cleartext` allows a `ws://` hub that is not on this computer. The
  access key then travels unencrypted. See
  [Cleartext links and certificates](cleartext-and-tls.md).

## Commands

### `doctor`

```bash
thalovant --identity _identity.json doctor
thalovant --identity _identity.json --json doctor
```

Runs identity, endpoint, connect, handshake, and transport checks. Exit 0 when
all pass, 1 otherwise.

`connect` passes only once the hub holds the session. A hub that refused this
client's key fails it, and the refusal is the detail:

```text
Thalovant doctor: failed
- identity: ok (0 ms) - site_id=...
- endpoint: ok (0 ms) - https://...
- connect: failed (391 ms) - The hub refused this client's Noise key: ... Re-pair, or share the key folder: ...
- transport: failed (144 ms) - The hub refused this client's Noise key: ...
```

`doctor` opens the connection itself, so a hub that is away shows as a failed
`connect` check in the report.

### `health`

```bash
thalovant --identity _identity.json health
```

Checks the live transport state. Prints `ok` and exits 0 only for a link the
hub holds. A link the hub refused prints `failed` with the refusal as
`last_error` and exits 1; `--json` adds `"error"` with the refusal's class
(`ThalovantClientKeyRejectedError` or `ThalovantHubRefusedError`). A `ws://` hub
this command will not dial is reported the same way, as
`ThalovantCleartextRefusedError`.

`health` and `doctor` take up to 0.75 s longer the first time a key is used
against a hub, for the same reason as `utter` and `emit`: see
[What `sent` means](#what-sent-means). Later runs are not slower.

### `ask`

```bash
thalovant --identity _identity.json ask "Tell me a joke"
thalovant --identity _identity.json --json ask "Tell me a joke"
```

Sends a text utterance and waits for the hub reply.

### `intents`

```bash
thalovant --identity _identity.json intents
thalovant --identity _identity.json intents --lang en-us --lang fr-fr --all
thalovant --identity _identity.json --json intents
```

Lists what the hub can be asked, grouped by skill, with the sentences a person
says to reach each intent in each language, as the skill wrote them (`{location}`
marks a slot). Two sentences per intent by default, `--all` for every one,
`--speakable` to print each pattern as one sentence a person could say, set the
way a person reads it (capitalised, closed with a question mark where the
language's rules say it asks; see `thalovant.listing`). The
hub's connection must be allowed to publish `ovos.intent.list` and
`ovos.intent.describe`; a hub allowed for only the engine manifests lists names
and says so, and so does a hub that simply never answers the listing.

### `utter`

```bash
thalovant --identity _identity.json utter "Turn on the lights"
```

Sends an utterance without waiting for a reply, prints `sent` and exits 0.
See [What `sent` means](#what-sent-means).

### `listen`

```bash
thalovant --identity _identity.json listen speak --timeout 30 --max-events 3
```

Prints matching events until `timeout` expires or `max-events` is reached.

### `skills`

```bash
export THALOVANT_API_TOKEN=tvpat_...   # or --token; THALOVANT_API_URL / --api-url override the API
thalovant skills list --hub <hub-id>
thalovant --json skills list --hub <hub-id>
thalovant skills add --hub <hub-id> skill-weather --version latest --wait
thalovant skills update --hub <hub-id> skill-weather --version 1.2.0 --wait --timeout 60
thalovant skills remove --hub <hub-id> skill-weather
```

Manages the skills one hub carries through the Thalovant API rather than
over a hub connection, so no identity file is involved: `list` needs a token
with `hubs:inspect`, the other three need `hubs:write` and a paid plan. The
hub is addressed by id, not slug, and hub-restricted tokens are honoured.
`list` prints one row per skill (`skill`, installed version, `state`, the
latest version when an update is available, and the runtime's last error);
`--json` prints the whole `HubSkillList` envelope. `add`, `update`, and `remove` print the
accepted operation and return at once; `--wait` polls it until the change
converges (`installed` or `removed`; a failed change exits non-zero with the
error), for at most `--timeout` seconds (default 120). Changes apply live on
the hub within about fifteen seconds. `--json` prints the typed result.

### `emit`

```bash
thalovant --identity _identity.json emit recognizer_loop:utterance \
  --data '{"utterances":["hello"],"lang":"en-us"}' \
  --context '{"source":"demo"}'
```

Emits a raw OVOS/HiveMind event, prints `sent` and exits 0. See
[What `sent` means](#what-sent-means).

### What `sent` means

`utter` and `emit` wait for no answer, so `sent` says less than it reads:

- **It does not mean the hub acted on the message.** A hub can take an event
  and drop it: no skill handles it, or its policy does not let this
  connection publish that type. Use `ask` when the answer matters.
- **Over MQTT a refusal cannot be seen.** A broker relays no close, so `sent`
  there means only that the message was published.
- It does mean the message was written to the link in full and the hub holds
  the session: it accepted this client's key and password.

When the hub refused the connection the command prints the reason on stderr
and exits 1. The usual one is a key the hub did not pin, after an identity
file was copied without the `hivemind` folder beside it:

```text
thalovant: The hub refused this client's Noise key: it pinned a different key
for this connection when it first connected. This client's key is in ...
Re-pair, or share the key folder: ...
```

With `--json`, `utter` and `emit` print `{"sent": true}`, or on a failure
`{"error": "ThalovantClientKeyRejectedError", "message": "...", "sent": false}`
on stdout, next to the line on stderr. Three cases print no JSON: arguments the
command line refuses (exit 2, usage on stderr), an interrupt (exit 130), and a
failure to close the connection after `{"sent": true}` was printed (exit 1, the
error on stderr; stdout keeps its one result).

The first `utter` or `emit` with a new key takes up to 0.75 s longer than the
later ones. On first contact the hub answers a key it accepts with silence and
one it refuses by closing, so the command waits out the time in which a close
is still a refusal. The message itself is not held back.
