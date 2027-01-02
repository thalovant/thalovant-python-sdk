"""A hub link without TLS is refused, and a certificate nobody checks is said out loud.

The WebSocket URL carries the access key in its query, so ``ws://`` beyond
this computer hands it to anyone on the path. The rule, which every SDK
mirrors (``docs/cleartext-and-tls.md``): ``ws://`` only to ``localhost``,
``127.0.0.0/8`` or ``::1``, or with ``allow_cleartext=True``. Nothing here
dials a hub: the refusal comes before that.

The tests that need a real TLS peer -- ``self_signed=True`` warning on a
connection, ``ca_file`` trusting a private CA, either one with a broken default
store -- are in
``test_noise_transports.py``; a ``ws://`` hub under another name, refused and
then allowed, is in ``test_wss_end_to_end.py``.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import json
import logging
import socket
import ssl
import threading
import time
import traceback
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import aiohttp
import pytest
from test_client import FakeTransport
from test_noise_lifecycle import Broker, Channel

import thalovant.cli as cli
from thalovant import _aiohttp
from thalovant import (
    AsyncHubSession,
    AsyncThalovantClient,
    HubDataPlaneEndpoints,
    HubProtocolSettings,
    HubSession,
    MqttBrokerCredentials,
    ThalovantCleartextRefusedError,
    ThalovantClient,
    ThalovantConnectionError,
    ThalovantIdentity,
)
from thalovant._cleartext import check_cleartext, cleartext_refusal, is_loopback_host
from thalovant._hive import AsyncHiveMindHTTPTransport, AsyncHiveMindWSSTransport
from thalovant._question import worth_waiting_for
from thalovant.errors import ThalovantHubRefusedError
from thalovant.models import ThalovantConnectionInfo
from thalovant.transport import HiveMindHTTPTransport, HiveMindMQTTTransport, HiveMindWSSTransport

# Made up for these tests; not a credential of anything.
ACCESS_KEY = "cle-synthetique-7f3a91"
USERAGENT = "satellite-de-Zoé-Bérubé"
AUTHORIZATION = base64.b64encode(f"{USERAGENT}:{ACCESS_KEY}".encode("utf-8")).decode("ascii")
#: The query a dialled URL ends with: the key, as the hub reads it.
QUERY = urlencode([("authorization", AUTHORIZATION)])

REFUSAL = (
    "Refusing ws:// to {host}: the access key would travel unencrypted. "
    "Use wss://, or pass allow_cleartext=True if you trust this network."
)


def hub(endpoint: str) -> ThalovantIdentity:
    """An identity whose WebSocket endpoint is *endpoint*."""
    return ThalovantIdentity(
        access_key=ACCESS_KEY,
        password="mot-de-passe-synthetique",
        site_id="cuisine",
        default_master="https://hub.example.test",
        default_port=443,
        data_plane_endpoints=HubDataPlaneEndpoints(wss=endpoint),
        protocols=HubProtocolSettings(wss=True, http=False),
    )


def wss(endpoint: str, **options: Any) -> AsyncHiveMindWSSTransport:
    """The asyncio WebSocket transport for *endpoint*; building it opens nothing."""
    return AsyncHiveMindWSSTransport(hub(endpoint), useragent=USERAGENT, **options)


# -- what counts as this computer ----------------------------------------------


@pytest.mark.parametrize(
    "host",
    ["localhost", "LOCALHOST", "Localhost", "127.0.0.1", "127.0.0.2", "127.255.255.254", "::1", "[::1]",
     "0:0:0:0:0:0:0:1"],
)
def test_loopback_is_localhost_127_slash_8_and_ipv6_one(host: str) -> None:
    assert is_loopback_host(host)


@pytest.mark.parametrize(
    "host",
    [None, "", "hub.example.test", "localhost.example.test", "a.localhost", "localhost.", "127.0.0.1.example.test",
     "0.0.0.0", "128.0.0.1", "126.255.255.255", "192.168.1.20", "10.0.0.7", "127.1", "2130706433",
     "::", "::2", "fe80::1", "2001:db8::7", "::ffff:127.0.0.1", "::1%lo"],
)
def test_nothing_else_is_loopback(host: str | None) -> None:
    assert not is_loopback_host(host)


# -- ws:// beyond this computer -----------------------------------------------------


@pytest.mark.parametrize(
    ("endpoint", "shown"),
    [
        ("ws://hub.example.test:5678/public", "hub.example.test"),
        ("ws://192.168.1.20:5678/", "192.168.1.20"),
        ("ws://[2001:db8::7]:5678/", "2001:db8::7"),
        ("ws://localhost.example.test/", "localhost.example.test"),
        ("ws://0.0.0.0:5678/", "0.0.0.0"),
        ("ws://[::ffff:127.0.0.1]:5678/", "::ffff:127.0.0.1"),
    ],
)
def test_ws_to_a_public_host_is_refused_by_default(endpoint: str, shown: str) -> None:
    transport = wss(endpoint)
    with pytest.raises(ThalovantCleartextRefusedError) as refused:
        asyncio.run(transport.connect())
    assert str(refused.value) == REFUSAL.format(host=shown)
    assert refused.value.host == shown
    # Nothing was started, and the URL that carries the key cannot be built.
    assert transport.connection_info().phase != "connecting"
    assert not transport.is_connected()
    with pytest.raises(ThalovantConnectionError, match="Refusing ws://"):
        transport._authorized_wss_url()


def test_the_synchronous_transport_refuses_the_same_way() -> None:
    transport = HiveMindWSSTransport(hub("ws://hub.example.test:5678/"), useragent=USERAGENT)
    assert transport.allow_cleartext is False
    with pytest.raises(ThalovantConnectionError) as refused:
        transport.connect()
    assert str(refused.value) == REFUSAL.format(host="hub.example.test")


def test_the_client_refuses_and_says_why() -> None:
    client = ThalovantClient(hub("ws://hub.example.test:5678/"), protocol="wss", useragent=USERAGENT)
    try:
        with pytest.raises(ThalovantConnectionError) as refused:
            client.connect(timeout=5)
        assert str(refused.value) == REFUSAL.format(host="hub.example.test")
    finally:
        client.close()


def test_the_refusal_holds_neither_the_key_nor_the_query_nor_the_userinfo() -> None:
    endpoint = "ws://berube:mot-secret-9@hub.example.test:5678/public/salon?room=cuisine&authorization=ancienne"
    transport = wss(endpoint)
    with pytest.raises(ThalovantConnectionError) as refused:
        asyncio.run(transport.connect())
    message = str(refused.value)
    assert message == REFUSAL.format(host="hub.example.test")
    for secret in (ACCESS_KEY, AUTHORIZATION, QUERY, USERAGENT, "authorization", "ancienne", "room=cuisine", "?",
                   "berube", "mot-secret-9", "@", "5678", "/public"):
        assert secret not in message
    # Nor does anything the refusal is chained to, or what the transport keeps of it.
    assert refused.value.__cause__ is None
    assert ACCESS_KEY not in repr(refused.value) and AUTHORIZATION not in repr(refused.value)
    assert transport.last_error() is None


def test_a_refusal_is_built_from_the_scheme_and_the_host_alone() -> None:
    assert str(cleartext_refusal("ws", "hub.example.test")) == REFUSAL.format(host="hub.example.test")
    for host in ("2001:db8::7", "[2001:db8::7]"):
        assert str(cleartext_refusal("ws", host)) == REFUSAL.format(host="2001:db8::7")
        assert cleartext_refusal("ws", host).host == "2001:db8::7"
    assert str(cleartext_refusal("ws", None)) == REFUSAL.format(host="a URL with no host")
    assert cleartext_refusal("ws", None).host == ""
    # A connection error to whoever does not know the type, and whole when it is copied.
    assert issubclass(ThalovantCleartextRefusedError, ThalovantConnectionError)
    assert not issubclass(ThalovantCleartextRefusedError, ThalovantHubRefusedError)
    copied = copy.copy(cleartext_refusal("ws", "hub.example.test"))
    assert copied.host == "hub.example.test" and str(copied) == REFUSAL.format(host="hub.example.test")
    with pytest.raises(ThalovantConnectionError):
        check_cleartext("ws", "hub.example.test")
    check_cleartext("ws", "hub.example.test", allow_cleartext=True)
    check_cleartext("ws", "127.0.0.1")


@pytest.mark.parametrize("call", ["ask", "emit"])
def test_a_call_that_connects_by_itself_says_why_too(call: str) -> None:
    """Without a ``connect()`` first, the reason is not buried under "transport failed"."""
    client = ThalovantClient(hub("ws://hub.example.test:5678/"), protocol="wss", useragent=USERAGENT)
    try:
        with pytest.raises(ThalovantCleartextRefusedError) as refused:
            if call == "ask":
                client.ask("quelle heure est-il", timeout=5)
            else:
                client.emit("speak", {"utterance": "bonjour"})
        assert str(refused.value) == REFUSAL.format(host="hub.example.test")
    finally:
        client.close()


def test_a_question_does_not_wait_for_a_link_that_is_refused_here() -> None:
    assert not worth_waiting_for(cleartext_refusal("ws", "hub.example.test"))
    assert worth_waiting_for(ThalovantConnectionError("the link dropped"))


def test_the_doctor_names_the_refusal() -> None:
    client = ThalovantClient(hub("ws://hub.example.test:5678/"), protocol="wss", useragent=USERAGENT)
    try:
        report = client.doctor()
    finally:
        client.close()
    checks = {check.name: check for check in report.checks}
    assert not report.ok and not checks["connect"].ok
    assert checks["connect"].detail == REFUSAL.format(host="hub.example.test")


def test_the_health_command_names_the_refusal(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Any
) -> None:
    class Refused:
        def __init__(self, identity: ThalovantIdentity, **options: Any) -> None: pass
        def healthcheck(self) -> None: raise cleartext_refusal("ws", "hub.example.test")
        def connection_info(self) -> ThalovantConnectionInfo: return ThalovantConnectionInfo()
        def close(self) -> None: pass

    monkeypatch.setattr(cli, "ThalovantClient", Refused)
    path = tmp_path / "_identity.json"
    path.write_text(
        json.dumps({
            "access_key": ACCESS_KEY, "password": "mot-de-passe-synthetique", "site_id": "cuisine",
            "default_master": "ws://hub.example.test", "default_port": 5678,
        }),
        encoding="utf-8",
    )
    path.chmod(0o600)
    assert cli.main(["--identity", str(path), "--json", "health"]) == 1
    printed = json.loads(capsys.readouterr().out)
    assert printed["error"] == "ThalovantCleartextRefusedError"
    assert printed["last_error"] == REFUSAL.format(host="hub.example.test")


# -- the sessions stop on it ------------------------------------------------------------


def test_run_raises_the_refusal_at_once() -> None:
    async def exercise() -> None:
        session = AsyncHubSession.for_identity(
            hub("ws://hub.example.test:5678/"), protocol="wss", useragent=USERAGENT
        )
        try:
            # The first step of the ladder is ten seconds: a retry would not fit in two.
            with pytest.raises(ThalovantCleartextRefusedError) as refused:
                await asyncio.wait_for(session.run(), 2)
            assert refused.value.host == "hub.example.test"
        finally:
            await session.close()

    asyncio.run(exercise())


def test_run_does_not_wait_out_its_ladder_when_another_call_met_the_refusal() -> None:
    async def exercise() -> None:
        tries = 0

        async def connect() -> Any:
            nonlocal tries
            tries += 1
            if tries == 1:
                raise ThalovantConnectionError("the network is down")
            raise cleartext_refusal("ws", "hub.example.test")

        session = AsyncHubSession(connect, settle_seconds=0)
        running = asyncio.ensure_future(session.run())
        try:
            await asyncio.sleep(0.1)
            # An ordinary failure is still waited out.
            assert tries == 1 and not running.done()
            with pytest.raises(ThalovantCleartextRefusedError):
                await session.connect()
            with pytest.raises(ThalovantCleartextRefusedError):
                await asyncio.wait_for(running, 2)
        finally:
            running.cancel()
            await session.close()

    asyncio.run(exercise())


def test_a_pending_question_gets_the_refusal_from_either_session() -> None:
    """Even on a session that had a link, where a dropped one is waited for up to six seconds."""
    tries: list[str] = []

    async def exercise() -> None:
        async def connect() -> Any:
            tries.append("async")
            raise cleartext_refusal("ws", "hub.example.test")

        session = AsyncHubSession(connect, settle_seconds=0)
        session._link_proven = True
        try:
            with pytest.raises(ThalovantCleartextRefusedError):
                await session.ask("quelle heure est-il", timeout=10)
        finally:
            await session.close()

    asyncio.run(exercise())

    def connect() -> Any:
        tries.append("sync")
        raise cleartext_refusal("ws", "hub.example.test")

    blocking = HubSession(connect, warm=False)
    blocking._link_proven = True
    try:
        with pytest.raises(ThalovantCleartextRefusedError):
            blocking.ask("quelle heure est-il", timeout=10)
    finally:
        blocking.close()
    assert tries == ["async", "sync"]


def test_the_blocking_session_stops_dialling_by_itself(caplog: pytest.LogCaptureFixture) -> None:
    now = [0.0]
    outcomes: list[BaseException | None] = [cleartext_refusal("ws", "hub.example.test")]
    tries: list[float] = []

    def connect() -> Any:
        tries.append(now[0])
        if outcomes[0] is not None:
            raise outcomes[0]
        return SimpleNamespace(
            connection_info=lambda: SimpleNamespace(phase="ready"), close=lambda: None, on=lambda *_: None,
            emit=lambda *_: "sent",
        )

    def settled() -> None:
        until = time.monotonic() + 5
        while session._dialing is not None:
            assert time.monotonic() < until, "the dial never ended"
            time.sleep(0.005)

    session = HubSession(connect, warm=False, clock=lambda: now[0])
    try:
        with caplog.at_level(logging.ERROR, logger="thalovant.session"):
            session.warm()
            settled()
            for _ in range(5):
                now[0] += 1000.0  # far past the ladder's ceiling
                session.warm()
                session.probe()
                settled()
        assert tries == [0.0]
        said = [record.getMessage() for record in caplog.records if record.name == "thalovant.session"]
        assert len(said) == 1 and REFUSAL.format(host="hub.example.test") in said[0]
        # A call still tries for itself, and says it.
        with pytest.raises(ThalovantCleartextRefusedError):
            session.emit("speak")
        # Any other failure is retried in the background, as before.
        outcomes[0] = ThalovantConnectionError("the network is down")
        with pytest.raises(ThalovantConnectionError, match="the network is down"):
            session.emit("speak")
        before = len(tries)
        now[0] += 1000.0
        session.probe()
        settled()
        assert len(tries) == before + 1
        outcomes[0] = None
        assert session.emit("speak") == "sent"
    finally:
        session.close()


# -- the opt-in -----------------------------------------------------------------------


def test_ws_to_a_public_host_is_allowed_with_allow_cleartext() -> None:
    transport = wss("ws://hub.example.test:5678/public", allow_cleartext=True)
    transport._preflight()
    assert transport._authorized_wss_url() == f"ws://hub.example.test:5678/public?{QUERY}"
    assert transport._pin_id() == "ws://hub.example.test:5678"
    assert HiveMindWSSTransport(
        hub("ws://hub.example.test:5678/"), useragent=USERAGENT, allow_cleartext=True
    ).allow_cleartext is True


def test_the_clients_hand_allow_cleartext_and_ca_file_to_the_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[dict[str, Any]] = []

    class Recorded(FakeTransport):
        def __init__(self, identity: ThalovantIdentity, **kwargs: Any) -> None:
            super().__init__()
            created.append(kwargs)

    monkeypatch.setattr("thalovant.client.HiveMindWSSTransport", Recorded)
    ThalovantClient(hub("ws://hub.example.test/"), protocol="wss")
    # Not given, not passed: a transport class that predates the options is built as before.
    assert "allow_cleartext" not in created[-1] and "ca_file" not in created[-1]
    ThalovantClient(hub("ws://hub.example.test/"), protocol="wss", allow_cleartext=True, ca_file="/etc/ca-maison.pem")
    assert created[-1]["allow_cleartext"] is True and created[-1]["ca_file"] == "/etc/ca-maison.pem"
    AsyncThalovantClient(hub("ws://hub.example.test/"), protocol="wss", allow_cleartext=True)
    assert created[-1]["allow_cleartext"] is True and "ca_file" not in created[-1]


def test_a_client_given_a_transport_does_not_take_its_options() -> None:
    transport = HiveMindWSSTransport(hub("wss://hub.example.test/"), useragent=USERAGENT)
    with pytest.raises(ValueError, match="to the transport you build"):
        ThalovantClient(hub("wss://hub.example.test/"), transport=transport, allow_cleartext=True)
    with pytest.raises(ValueError, match="to the transport you build"):
        ThalovantClient(hub("wss://hub.example.test/"), transport=transport, ca_file="/etc/ca-maison.pem")


def test_the_cli_passes_the_two_options_only_when_asked(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    built: list[dict[str, Any]] = []

    class Recorded:
        def __init__(self, identity: ThalovantIdentity, **options: Any) -> None:
            built.append(options)

    monkeypatch.setattr(cli, "ThalovantClient", Recorded)
    path = tmp_path / "_identity.json"
    path.write_text(
        json.dumps({
            "access_key": ACCESS_KEY, "password": "mot-de-passe-synthetique", "site_id": "cuisine",
            "default_master": "https://hub.example.test", "default_port": 443,
        }),
        encoding="utf-8",
    )
    path.chmod(0o600)
    parser = cli._build_parser()
    cli._client_from_args(parser.parse_args(["--identity", str(path), "health"]))
    assert built[-1] == {}
    cli._client_from_args(parser.parse_args(
        ["--identity", str(path), "--allow-cleartext", "--ca-file", "/etc/ca-maison.pem", "health"]
    ))
    assert built[-1] == {"allow_cleartext": True, "ca_file": "/etc/ca-maison.pem"}


# -- this computer, and TLS ---------------------------------------------------------


@pytest.mark.parametrize(
    "endpoint",
    ["ws://localhost:5678/", "ws://LOCALHOST:5678/", "ws://127.0.0.1:5678/", "ws://127.8.9.10:5678/",
     "ws://[::1]:5678/", "ws://[0:0:0:0:0:0:0:1]:5678/"],
)
def test_ws_to_this_computer_is_allowed_by_default(endpoint: str) -> None:
    transport = wss(endpoint)
    assert transport.allow_cleartext is False
    transport._preflight()
    assert transport._authorized_wss_url() == f"{endpoint}?{QUERY}"


@pytest.mark.parametrize(
    ("endpoint", "pin"),
    [
        ("wss://hub.example.test/public", "wss://hub.example.test:443"),
        ("wss://192.168.1.20:8443/", "wss://192.168.1.20:8443"),
        ("wss://[2001:db8::7]/", "wss://[2001:db8::7]:443"),
    ],
)
def test_wss_is_unchanged(endpoint: str, pin: str) -> None:
    transport = wss(endpoint)
    transport._preflight()
    assert transport._authorized_wss_url() == f"{endpoint}?{QUERY}"
    assert transport._pin_id() == pin
    # The opt-in changes nothing about a TLS link.
    allowed = wss(endpoint, allow_cleartext=True)
    assert allowed._authorized_wss_url() == transport._authorized_wss_url()
    assert allowed._pin_id() == pin


def test_https_polling_has_no_cleartext_form_whatever_is_allowed() -> None:
    identity = ThalovantIdentity(
        access_key=ACCESS_KEY, password="mot-de-passe-synthetique", site_id="cuisine",
        default_master="http://hub.example.test", default_port=5679,
    )
    transport = AsyncHiveMindHTTPTransport(identity, useragent=USERAGENT, allow_cleartext=True)
    with pytest.raises(ThalovantConnectionError, match="Refusing to use the HTTP transport over http://"):
        asyncio.run(transport.connect())
    with pytest.raises(TypeError):
        HiveMindHTTPTransport(identity, useragent=USERAGENT, allow_cleartext=True)


def test_an_mqtt_broker_without_tls_is_refused_and_nothing_opts_out() -> None:
    """The broker password has no cleartext path: ``mqtt://`` and ``tcp://`` are dialled only with TLS."""
    for endpoint in ("mqtt://broker.example.test:1883", "tcp://broker.example.test:1883"):
        identity = ThalovantIdentity(
            access_key=ACCESS_KEY, password="mot-de-passe-synthetique", site_id="cuisine",
            default_master="https://hub.example.test", default_port=443,
            mqtt=MqttBrokerCredentials(
                endpoint=endpoint, username="zoe", password="mot-du-courtier", topic_prefix="hivemind/cuisine",
                tls=False,
            ),
        )
        transport = HiveMindMQTTTransport(identity, useragent=USERAGENT, allow_cleartext=True)
        with pytest.raises(ThalovantConnectionError, match="requires a broker connection with TLS"):
            transport.connect()


# -- a link to this computer stays on it ----------------------------------------------

PROXY = "http://proxy.example.test:3128"
LOOPBACK_URLS = ["ws://localhost:5678/", "ws://LOCALHOST:5678/", "ws://127.0.0.1:5678/", "ws://127.8.9.10:5678/",
                 "ws://[::1]:5678/"]


@pytest.fixture(params=["HTTP_PROXY", "ALL_PROXY", "http_proxy", "all_proxy"])
def proxied(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """An environment that names a proxy, and no ``NO_PROXY``."""
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    monkeypatch.delenv("REQUEST_METHOD", raising=False)
    monkeypatch.setenv(request.param, PROXY)
    return str(request.param)


def _dialled_through(transport: AsyncHiveMindWSSTransport, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The options the WebSocket is dialled with; the dial itself is stopped."""
    dialled: list[dict[str, Any]] = []

    class Session:
        def ws_connect(self, url: str, **options: Any) -> None:
            dialled.append(options)
            raise OSError("stopped before a socket")

    monkeypatch.setattr(transport, "_http_session", Session)
    with pytest.raises(ThalovantConnectionError, match="Could not reach the hub"):
        asyncio.run(transport._new_carrier().open(1.0))
    assert len(dialled) == 1
    return dialled[0]


@pytest.mark.parametrize("endpoint", LOOPBACK_URLS)
def test_a_ws_link_to_this_computer_never_uses_a_proxy(
    endpoint: str, proxied: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The proxy would be handed the URL, and the access key in it."""
    assert _dialled_through(wss(endpoint), monkeypatch)["proxy"] is None
    # The opt-in is for other hosts; it does not bring the proxy back for this one.
    assert _dialled_through(wss(endpoint, allow_cleartext=True), monkeypatch)["proxy"] is None


def test_an_allowed_ws_link_to_another_host_keeps_its_proxy(proxied: str, monkeypatch: pytest.MonkeyPatch) -> None:
    transport = wss("ws://hub.example.test:5678/", allow_cleartext=True)
    assert _dialled_through(transport, monkeypatch)["proxy"] == PROXY


def test_tls_links_keep_their_proxy_and_http_to_this_computer_has_none(
    proxied: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", PROXY)
    for host in ("hub.example.test", "localhost", "127.0.0.1", "[::1]"):
        assert _aiohttp.proxy_for(f"wss://{host}:8443/") == PROXY
        assert _aiohttp.proxy_for(f"https://{host}:8443/") == PROXY
    for host in ("localhost", "LOCALHOST", "127.0.0.1", "[::1]"):
        assert _aiohttp.proxy_for(f"http://{host}:8080/") is None
    # The same literal test as the refusal: a name that only looks local is not.
    for host in ("localhost.example.test", "a.localhost", "hub.example.test"):
        assert _aiohttp.proxy_for(f"http://{host}:8080/") == PROXY


def test_a_session_of_the_callers_is_given_no_proxy_option(proxied: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its proxy settings are the caller's, as its TLS settings are."""
    transport = wss("ws://127.0.0.1:5678/", session=object())
    assert "proxy" not in _dialled_through(transport, monkeypatch)


# -- a redirect is not followed ------------------------------------------------------


class Redirecting:
    """A local server that answers every request with a redirect to another local port."""

    def __init__(self) -> None:
        self.status = 302
        #: The path and query of each request it got.
        self.asked: list[str] = []
        #: Where it points to: a listener nobody serves, so any contact stays in its queue.
        self.target = socket.create_server(("127.0.0.1", 0))
        self.target.settimeout(0.2)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: Any) -> None:
                pass

            def do_GET(self) -> None:
                outer.asked.append(self.path)
                self.send_response(outer.status)
                # The worst case: the new address repeats the query, and the key.
                self.send_header("Location", outer.location + self.path)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.worker = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.worker.start()

    @property
    def location(self) -> str:
        return f"http://127.0.0.1:{self.target.getsockname()[1]}"

    @property
    def endpoint(self) -> str:
        return f"ws://127.0.0.1:{self.server.server_port}/"

    def contacted(self) -> bool:
        """Whether anything connected to the address the redirect names."""
        try:
            connection, _ = self.target.accept()
        except TimeoutError:
            return False
        connection.close()
        return True

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(1)
        self.target.close()


@pytest.fixture
def redirecting() -> Iterator[Redirecting]:
    server = Redirecting()
    yield server
    server.close()


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_of_the_websocket_request_is_not_followed(
    status: int, redirecting: Redirecting, tmp_path: Any
) -> None:
    redirecting.status = status
    transport = wss(redirecting.endpoint, noise_state_dir=str(tmp_path))

    async def exercise() -> list[ThalovantConnectionError]:
        caught = []
        for _ in range(2):  # a failed connection like another: it can be tried again
            with pytest.raises(ThalovantConnectionError, match="answered with a redirect") as refused:
                await transport.connect()
            caught.append(refused.value)
        await transport.aclose()
        return caught

    for error in asyncio.run(exercise()):
        assert type(error) is ThalovantConnectionError
        assert worth_waiting_for(error)
        # The causes too: they are what a log of the traceback shows.
        shown = "".join(traceback.format_exception(error))
        for secret in (ACCESS_KEY, AUTHORIZATION[:16], redirecting.location):
            assert secret not in shown
    assert "redirect" in str(transport.connection_info().last_error)
    # Read, not compared as written: aiohttp may spell the query another way.
    assert [parse_qs(urlsplit(path).query) for path in redirecting.asked] == [{"authorization": [AUTHORIZATION]}] * 2
    assert not redirecting.contacted()


def test_a_trace_of_the_callers_against_redirects_is_left_as_it_is(
    redirecting: Redirecting, tmp_path: Any
) -> None:
    """The trace the docs gave before the SDK refused redirects on any session.

    It is not needed any more (``test_redirects_on_a_callers_session.py``), and
    a session that has it keeps it: the SDK adds and removes nothing.
    """

    async def no_redirect(session: Any, context: Any, params: Any) -> None:
        params.response.close()
        raise aiohttp.ClientError("redirect refused")

    async def exercise() -> None:
        trace = aiohttp.TraceConfig()
        trace.on_request_redirect.append(no_redirect)
        async with aiohttp.ClientSession(trace_configs=[trace]) as session:
            transport = wss(redirecting.endpoint, noise_state_dir=str(tmp_path), session=session)
            with pytest.raises(ThalovantConnectionError):
                await transport.connect()
            assert session.trace_configs == [trace]
            assert not session.closed

    asyncio.run(exercise())
    assert len(redirecting.asked) == 1
    assert not redirecting.contacted()


def test_https_polling_asks_for_no_redirect_on_any_session(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[dict[str, Any]] = []

    class Session:
        def request(self, method: str, url: str, **options: Any) -> None:
            asked.append(options)
            raise OSError("stopped before a socket")

    async def exercise(transport: AsyncHiveMindHTTPTransport) -> None:
        with pytest.raises(ThalovantConnectionError, match="HTTP request failed"):
            await transport._new_carrier().request("/connect", method="POST")

    for options in ({}, {"session": object()}):
        transport = AsyncHiveMindHTTPTransport(hub("wss://hub.example.test/"), useragent=USERAGENT, **options)
        monkeypatch.setattr(transport, "_http_session", Session)
        asyncio.run(exercise(transport))
    assert [options["allow_redirects"] for options in asked] == [False, False]


# -- a certificate nobody checks ----------------------------------------------------


def _unverified_warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [
        record for record in caplog.records
        if record.name == "thalovant.transport" and record.levelno == logging.WARNING
        and "certificate checks are off" in record.getMessage()
    ]


def test_self_signed_turns_the_check_off_and_the_default_keeps_it_on() -> None:
    assert wss("wss://hub.example.test/", self_signed=True)._ssl() is False
    assert wss("wss://hub.example.test/").self_signed is False
    assert wss("wss://hub.example.test/", session=object())._ssl() is True


def test_the_warning_names_the_host_and_nothing_secret(caplog: pytest.LogCaptureFixture) -> None:
    transport = wss("wss://berube:mot-secret-9@hub.example.test/public?room=cuisine", self_signed=True)
    with caplog.at_level(logging.WARNING, logger="thalovant.transport"):
        transport._warn_unverified()
    warnings = _unverified_warnings(caplog)
    assert len(warnings) == 1
    text = warnings[0].getMessage()
    assert "hub.example.test" in text and "self_signed=True" in text and "ca_file" in text
    for secret in (ACCESS_KEY, AUTHORIZATION, QUERY, "berube", "mot-secret-9", "room=cuisine"):
        assert secret not in text


def test_no_warning_when_the_certificate_is_checked_or_there_is_none(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="thalovant.transport"):
        wss("wss://hub.example.test/")._warn_unverified()
        wss("wss://hub.example.test/", ca_file="/etc/ca-maison.pem")._warn_unverified()
        # ws:// to this computer has no certificate to leave unchecked.
        wss("ws://127.0.0.1:5678/", self_signed=True)._warn_unverified()
    assert _unverified_warnings(caplog) == []


def test_self_signed_warns_once_for_each_connection(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``connect()`` warns once: the XX attempt that follows a refused KK is the same connection."""
    transport = wss("wss://hub.example.test/", self_signed=True)
    attempts: list[int] = []

    async def refused_then_stopped(old: Any, generation: int) -> None:
        attempts.append(generation)
        transport._connecting = False
        if len(attempts) == 1:
            transport._protocol = SimpleNamespace(kk_failed=True)
            raise ThalovantHubRefusedError("refused on KK")
        raise ThalovantConnectionError("stopped before a socket")

    monkeypatch.setattr(transport, "_attempt", refused_then_stopped)
    with caplog.at_level(logging.WARNING, logger="thalovant.transport"):
        with pytest.raises(ThalovantConnectionError, match="stopped before a socket"):
            asyncio.run(transport.connect())
    assert len(attempts) == 2
    assert len(_unverified_warnings(caplog)) == 1
    # The next connection warns again.
    with caplog.at_level(logging.WARNING, logger="thalovant.transport"):
        with pytest.raises(ThalovantConnectionError, match="stopped before a socket"):
            asyncio.run(transport.connect())
    assert len(_unverified_warnings(caplog)) == 2


# -- a private CA ---------------------------------------------------------------------


def test_ca_file_and_self_signed_do_not_go_together() -> None:
    with pytest.raises(ValueError, match="ca_file or self_signed=True, not both"):
        wss("wss://hub.example.test/", ca_file="/etc/ca-maison.pem", self_signed=True)
    with pytest.raises(ValueError, match="ca_file or self_signed=True, not both"):
        HiveMindHTTPTransport(
            hub("wss://hub.example.test/"), useragent=USERAGENT, ca_file="/etc/ca-maison.pem", self_signed=True
        )


@pytest.mark.parametrize("blank", ["", " ", "\t\n"])
def test_an_empty_ca_file_is_refused_before_any_trust_store_is_read(
    blank: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Any
) -> None:
    """``ssl`` reads an empty path as "the system's authorities", which is not what was asked for."""
    def never(*_: Any, **__: Any) -> None:
        raise AssertionError("a TLS context was created")

    monkeypatch.setattr(_aiohttp.ssl, "create_default_context", never)
    identity = ThalovantIdentity(
        access_key=ACCESS_KEY, password="mot-de-passe-synthetique", site_id="cuisine",
        default_master="https://hub.example.test", default_port=443,
        data_plane_endpoints=HubDataPlaneEndpoints(wss="wss://hub.example.test/"),
        protocols=HubProtocolSettings(wss=True, http=True, mqtt=True),
        mqtt=MqttBrokerCredentials(
            endpoint="mqtts://broker.example.test:8883", username="zoe", password="mot-du-courtier",
            topic_prefix="hivemind/cuisine",
        ),
    )
    for transport in (
        HiveMindWSSTransport, HiveMindHTTPTransport, HiveMindMQTTTransport,
        AsyncHiveMindWSSTransport, AsyncHiveMindHTTPTransport,
    ):
        with pytest.raises(ValueError, match="ca_file is empty"):
            transport(identity, useragent=USERAGENT, ca_file=blank)
    for client in (ThalovantClient, AsyncThalovantClient):
        for protocol in ("wss", "https", "mqtt"):
            with pytest.raises(ValueError, match="ca_file is empty"):
                client(identity, protocol=protocol, ca_file=blank)
    # Nor when it is emptied later, or asked for directly.
    with pytest.raises(ValueError, match="ca_file is empty"):
        _aiohttp.ca_file_context(blank)

    path = tmp_path / "_identity.json"
    path.write_text(
        json.dumps({
            "access_key": ACCESS_KEY, "password": "mot-de-passe-synthetique", "site_id": "cuisine",
            "default_master": "https://hub.example.test", "default_port": 443,
        }),
        encoding="utf-8",
    )
    path.chmod(0o600)
    assert cli.main(["--identity", str(path), "--ca-file", blank, "health"]) == 1
    assert "ca_file is empty" in capsys.readouterr().err


def test_a_ca_file_that_cannot_be_read_is_an_error_not_another_trust_store(tmp_path: Any) -> None:
    missing = str(tmp_path / "absente.pem")
    transport = wss("wss://hub.example.test/", ca_file=missing)
    with pytest.raises(ThalovantConnectionError, match="Could not load ca_file") as failed:
        transport._ssl()
    assert "absente.pem" in str(failed.value) and "FileNotFoundError" in str(failed.value)
    empty = tmp_path / "vide.pem"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(ThalovantConnectionError, match="Could not load ca_file"):
        wss("wss://hub.example.test/", ca_file=str(empty))._ssl()
    # On a caller's own session too: ca_file decides, the session's settings do not.
    with pytest.raises(ThalovantConnectionError, match="Could not load ca_file"):
        wss("wss://hub.example.test/", ca_file=missing, session=object())._ssl()


@pytest.mark.parametrize("carrier", [AsyncHiveMindWSSTransport, AsyncHiveMindHTTPTransport])
@pytest.mark.parametrize(
    ("options", "expected"),
    [({}, ["public"]), ({"ca_file": "/etc/ca-maison.pem"}, ["/etc/ca-maison.pem"]), ({"self_signed": True}, [])],
)
def test_a_link_reads_only_the_trust_it_uses_and_off_the_loop(
    carrier: Any, options: dict[str, Any], expected: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The SDK's own session included: with ``ca_file`` a broken default store must not matter."""
    read: list[tuple[str, int]] = []
    public_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

    def public(**_: Any) -> ssl.SSLContext:
        # Kept after the first read, as client_ssl() keeps it.
        if not any(name == "public" for name, _ in read):
            read.append(("public", threading.get_ident()))
        return public_context

    def private(ca_file: str) -> ssl.SSLContext:
        read.append((ca_file, threading.get_ident()))
        return ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

    monkeypatch.setattr(_aiohttp, "client_ssl", public)
    monkeypatch.setattr(_aiohttp, "ca_file_context", private)
    transport = carrier(hub("wss://hub.example.test/"), useragent=USERAGENT, **options)
    transport._protocol = SimpleNamespace(ready=False)
    transport._connecting = True

    class Stopped:
        is_socket = True

        async def open(self, timeout: float) -> None:
            # Where a carrier makes the session it dials with.
            assert transport._http_session() is transport._own_session
            raise OSError("stopped before a socket")

    async def exercise() -> None:
        try:
            with pytest.raises(OSError, match="stopped before a socket"):
                await transport._handshake(Stopped(), transport._generation)
        finally:
            await transport._close_owned_session()

    asyncio.run(exercise())
    assert [name for name, _ in read] == expected
    assert threading.get_ident() not in {thread for _, thread in read}


def test_mqtt_checks_the_broker_against_the_ca_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """The broker connection is told the CA file; without one it is set up exactly as before."""
    from thalovant import _noise_runtime

    identity = ThalovantIdentity(
        access_key=ACCESS_KEY, password="mot-de-passe-synthetique", site_id="cuisine",
        default_master="https://hub.example.test", default_port=443,
        mqtt=MqttBrokerCredentials(
            endpoint="mqtts://broker.example.test:8883", username="zoe", password="mot-du-courtier",
            topic_prefix="hivemind/cuisine",
        ),
    )
    tls: list[dict[str, Any]] = []

    class Recording(Broker):
        def username_pw_set(self, *args: Any) -> None: pass
        def tls_set(self, **options: Any) -> None: tls.append(options)
        def will_set(self, *args: Any, **kwargs: Any) -> None: pass
        def connect(self, *args: Any, **kwargs: Any) -> None: raise OSError("synthetic dial failure")

    class Unreadable(Recording):
        def tls_set(self, **options: Any) -> None: raise FileNotFoundError(options["ca_certs"])

    monkeypatch.setattr(_noise_runtime, "NoiseChannel", Channel)

    def connect(broker: type, **options: Any) -> HiveMindMQTTTransport:
        module = SimpleNamespace(Client=broker, CallbackAPIVersion=SimpleNamespace(VERSION2=2))
        transport = HiveMindMQTTTransport(identity, useragent=USERAGENT, send_timeout=0.05, **options)
        monkeypatch.setattr(transport, "_load_mqtt_module", lambda: module)
        return transport

    with pytest.raises(OSError, match="synthetic dial failure"):
        connect(Recording).connect()
    assert tls[-1] == {}
    with pytest.raises(OSError, match="synthetic dial failure"):
        connect(Recording, ca_file="/etc/ca-maison.pem").connect()
    assert tls[-1] == {"ca_certs": "/etc/ca-maison.pem"}
    with pytest.raises(ThalovantConnectionError, match="Could not load ca_file") as failed:
        connect(Unreadable, ca_file="/etc/absente.pem").connect()
    assert "absente.pem" in str(failed.value)
