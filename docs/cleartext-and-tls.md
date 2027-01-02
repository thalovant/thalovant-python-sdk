# Hub links without TLS, and certificates

Limits first:

- **A `ws://` hub on your own network stops connecting until you opt in.** `ws://192.168.1.20:5678`, `ws://hub.local` and a container name such as `ws://hub:5678` are all refused. Loopback is the only exception.
- `allow_cleartext=True` protects nothing. Anyone on the path reads the access key. The conversation itself stays encrypted by the Noise handshake.
- `self_signed=True` checks nothing. Anyone on the path can pose as the hub and take the access key.
- **A hub address that answers with a redirect does not connect**, on the SDK's session and on one you pass in. Use the hub's own address.

## The rule for `ws://`

The WebSocket URL carries the hub access key in its query, so without TLS the key travels in the clear.

1. `wss://` is always allowed. Nothing changes for it.
2. `ws://` is allowed when the host in the URL is loopback: `localhost` in any case, an IPv4 address in `127.0.0.0/8`, or `::1`.
3. Any other `ws://` link is refused, unless the caller passed `allow_cleartext=True`. The default is `False`.
4. The host is read as written. No name is looked up, so a name that points at `127.0.0.1` is not loopback. Neither are `localhost.`, `a.localhost`, `0.0.0.0`, `127.1` or `::ffff:127.0.0.1`.
5. The refusal comes before the key is added to the URL and before anything is dialled.
6. It is a `ThalovantCleartextRefusedError`, a kind of `ThalovantConnectionError`. Its `host` is the host in the URL. The message names that host, an IPv6 address without brackets, and never the key, the query, the port, the path or a `user:password@`:

    ```text
    Refusing ws:// to hub.example.com: the access key would travel unencrypted. Use wss://, or pass allow_cleartext=True if you trust this network.
    ```

7. Nothing retries it, because only the caller can change the answer. A loop that keeps a link up ends with this error at once, before its rule for a hub that cannot be reached. If another call meets the refusal while the loop waits for its next attempt, the loop says so at once as well.
8. A question does not wait for the link. `connect()`, `ask()`, `emit()` and the other sends raise the error as it is, at the first try. `doctor()` and the health check give it as the reason.
9. A `ws://` link to loopback never goes through a proxy named in the environment (`HTTP_PROXY`, `ALL_PROXY`), with or without `NO_PROXY`, because the proxy would receive the key. Other links use the proxy as before, including `ws://` to another host with the opt-in.
10. A redirect is never followed, for `ws://`, `wss://` and HTTPS polling, on the SDK's session and on one you pass in. A hub does not answer with one, and the new address could be another host or have no TLS. The connection fails before anything is sent to the new address, with an ordinary `ThalovantConnectionError`, so it is retried like any other failed connection. Over WebSocket the message says that the address answered with a redirect; it names neither the key nor the new address.

```python
client = ThalovantClient(identity, protocol="wss", allow_cleartext=True)
```

`AsyncThalovantClient`, `HiveMindWSSTransport` and `AsyncHubSession.for_identity` take the same argument. On the command line it is `--allow-cleartext`. If you build the transport yourself, give it to the transport: a client given both raises `ValueError`.

`AsyncHubSession.run()` raises the error. `HubSession` has no loop to raise it from: it stops connecting in the background and logs the reason once, as an error on `thalovant.session`. Each call on it still tries, and raises.

A `session` you pass to `AsyncThalovantClient` or a transport is yours, its proxy included. One made with `trust_env=True` or with a `proxy` can send a loopback link, and the key, to that proxy.

Redirects are refused on it as well, however it was made. The SDK asks for none on each request it sends and does not change your session: your own requests on it follow redirects as before. A trace against redirects that you added for an earlier version is no longer needed.

- aiohttp's `ws_connect` takes no such option, so the SDK runs aiohttp's own connect routine (`ClientSession._ws_connect`) with the option added to its request. If an aiohttp release drops that routine, the connection fails before anything is sent. If one stops sending through the session's `request`, the socket is closed and the connection fails, but that request has gone out. Both errors say what happened. Checked on aiohttp 3.11.0 and 3.14.5.
- An object that is not an `aiohttp.ClientSession` is used through its own `ws_connect`. The SDK cannot say what that one follows.
- A subclass of `ClientSession` that overrides `ws_connect` is not called through its override: the SDK calls aiohttp's routine. Its `request` is.

HTTPS polling and MQTT have no such option, because they never run without TLS. An `http://` hub and a broker without TLS are refused whatever you pass. A broker written `mqtt://` or `tcp://` is dialled with TLS when its credentials say `tls: true`, and refused otherwise.

## A hub with its own certificate

Give the SDK the certificate of the authority that signed it, or the hub's own certificate if it is self-signed:

```python
client = ThalovantClient(identity, ca_file="/etc/thalovant/home-ca.pem")
```

- The file is a PEM bundle. For this connection it replaces the public authorities. The host name is still checked, so the certificate must name the host you dial.
- It works over WebSocket, HTTPS polling and MQTT, and as `--ca-file` on the command line.
- It is read again at each connection. A file that is missing or holds no certificate is an error; nothing else is trusted in its place.
- An empty or blank `ca_file`, for example from an empty environment variable, raises `ValueError` when the client is made. It is never read as "use the public authorities". Leave the option out for that.
- From Python 3.13, certificates are checked more strictly. A CA made by an old script can be refused there and accepted by an older Python. Make a new one.

`self_signed=True` is the last resort: no verification at all. Each connection made with it logs one warning on `thalovant.transport`. It cannot be combined with `ca_file`, and MQTT ignores it: a broker's certificate is always checked.

## For the other SDKs

Same rule, same wording, same default, same error name where the language allows it. The link-keeping vectors do not change: this refusal is not something a hub said, so `LinkSupervisor` is not asked about it. The option is `allowCleartext` or `AllowCleartext` where the language writes names that way, and the message names it as the language does.

Tests to have: another host refused by default and allowed with the option; `localhost`, `127.0.0.1` and `[::1]` allowed; `wss://` unchanged; neither the key nor the query in the message; nothing dialled; the keep-up loop ends at the first refusal, also when another call met it during a wait; a question asked after the link dropped does not wait for it; an ordinary connection failure is still retried; with `HTTP_PROXY` or `ALL_PROXY` set, `localhost` in any case, `127.0.0.1` and `[::1]` are dialled directly; an upgrade answered with a redirect fails, the new address is never contacted, and the message holds neither the key nor that address; the same with an HTTP client the caller supplied and left at its defaults, where the language lets the SDK decide (redirect to another host, to `http://` and to the same host).

Python: `src/thalovant/_cleartext.py` (`is_loopback_host`, `check_cleartext`), `AsyncHiveMindWSSTransport._endpoint`, `AsyncHiveMindTransport._ssl`, `_refusing_redirects` and `_open_websocket` (`src/thalovant/_hive.py`), `AsyncHubSession._keep_up` and `HubSession.warm` (`src/thalovant/session.py`); `tests/test_cleartext_and_tls.py`, `tests/test_redirects_on_a_callers_session.py`.
