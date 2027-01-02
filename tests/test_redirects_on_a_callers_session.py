"""A session the caller passes in follows no redirect either.

A request that carries the hub access key or an API token is not sent on by a
redirect: the new address could be another host, or have no TLS
(``docs/cleartext-and-tls.md``, rule 10). For a session the SDK makes, that is
held by ``test_cleartext_and_tls.py`` and ``test_control_security.py``. Here
the session is the caller's and made with no option at all, so it follows a
redirect whenever it is left to: an ``aiohttp.ClientSession`` for the
WebSocket, HTTPS polling and the asyncio API client, a ``requests.Session``
for the blocking API client.

Every server is on this computer. The redirect repeats the path and the query,
which is the worst case: followed, it hands the key to the new address.
"""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import socket
import ssl
import threading
import traceback
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

import aiohttp
import pytest
import requests
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fake_hub import FakeHub, speak_back

from thalovant import (
    AsyncThalovantClient,
    AsyncThalovantControlPlane,
    HubDataPlaneEndpoints,
    HubProtocolSettings,
    ThalovantAPIError,
    ThalovantConnectionError,
    ThalovantControlPlane,
    ThalovantIdentity,
)
from thalovant._hive import AsyncHiveMindHTTPTransport, AsyncHiveMindWSSTransport, _RedirectsOff
from thalovant._question import worth_waiting_for
from thalovant.transport import HiveMindWSSTransport

# Made up for these tests; not a credential of anything.
ACCESS_KEY = "cle-synthetique-4c81d0"
USERAGENT = "satellite-de-Zoé-Bérubé"
AUTHORIZATION = base64.b64encode(f"{USERAGENT}:{ACCESS_KEY}".encode("utf-8")).decode("ascii")
TOKEN = "jeton-synthetique-9e27b5"
PASSWORD = "mot-de-passe-synthetique-d41c"

#: Where a redirect can lead. ``http://`` leaves TLS; the same host is asked a second time.
WHERE = ["another host", "http://", "the same host"]
STATUSES = [301, 302, 303, 307, 308]


@dataclass
class Asked:
    """One request a server got."""

    path: str
    #: Names in small letters.
    headers: dict[str, str]
    body: bytes


class Origin:
    """A local server that answers every request with a redirect, over TLS when given a certificate.

    ``where`` chooses the address the redirect names. ``target`` is a listener
    nobody serves, so whatever a redirect sends on stays in its queue.
    """

    def __init__(self, certificate: tuple[str, str] | None = None) -> None:
        self.status = 302
        self.where = "another host"
        self.tls = certificate is not None
        self.asked: list[Asked] = []
        self.target = socket.create_server(("127.0.0.1", 0))
        self.target.settimeout(0.2)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: Any) -> None:
                pass

            def do_GET(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                headers = {name.lower(): value for name, value in self.headers.items()}
                outer.asked.append(Asked(self.path, headers, body))
                self.send_response(outer.status)
                self.send_header("Location", outer.location(self.path))
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_POST = do_GET

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        if certificate is not None:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(*certificate)
            self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.worker = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.worker.start()

    @property
    def port(self) -> int:
        return int(self.server.server_port)

    @property
    def named(self) -> str:
        """The address the redirect names, without the path and the query it repeats."""
        target = self.target.getsockname()[1]
        if self.where == "another host":
            # The server is dialled as 127.0.0.1: the same machine under another name.
            return f"{'https' if self.tls else 'http'}://localhost:{target}"
        if self.where == "http://":
            return f"http://127.0.0.1:{target}"
        return "/ailleurs"

    def location(self, path: str) -> str:
        if self.where == "the same host":
            query = urlsplit(path).query
            return self.named + (f"?{query}" if query else "")
        return self.named + path

    def contacted(self) -> bool:
        """Whether anything connected to the address the redirect names."""
        try:
            connection, _ = self.target.accept()
        except TimeoutError:
            return False
        connection.close()
        return True

    def paths(self) -> list[str]:
        return [urlsplit(asked.path).path for asked in self.asked]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(1)
        self.target.close()


@pytest.fixture(scope="module")
def certificate(tmp_path_factory: pytest.TempPathFactory) -> tuple[str, str]:
    """A certificate for ``127.0.0.1`` and ``localhost`` that signs itself, and its key, as PEM files."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(timezone.utc)
    names = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    signed = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName(names), False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .sign(key, hashes.SHA256())
    )
    folder = tmp_path_factory.mktemp("tls")
    cert_path, key_path = folder / "cert.pem", folder / "tls.key"
    cert_path.write_bytes(signed.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return str(cert_path), str(key_path)


@pytest.fixture
def origin(certificate: tuple[str, str]) -> Iterator[Origin]:
    """A redirecting server behind TLS, as a hub or the API is."""
    server = Origin(certificate)
    yield server
    server.close()


@pytest.fixture
def plain_origin() -> Iterator[Origin]:
    """A redirecting server without TLS: a ``ws://`` hub on this computer."""
    server = Origin()
    yield server
    server.close()


def hub(origin: Origin) -> ThalovantIdentity:
    """An identity whose hub is *origin*, for the WebSocket and for HTTPS polling."""
    scheme = "wss" if origin.tls else "ws"
    return ThalovantIdentity(
        access_key=ACCESS_KEY,
        password=PASSWORD,
        site_id="cuisine",
        default_master="https://127.0.0.1",
        default_port=origin.port,
        data_plane_endpoints=HubDataPlaneEndpoints(wss=f"{scheme}://127.0.0.1:{origin.port}/"),
        protocols=HubProtocolSettings(wss=True, http=True),
    )


def trusting(certificate: tuple[str, str]) -> aiohttp.ClientSession:
    """A session as a caller makes one for a private CA. Nothing in it is about redirects."""
    context = ssl.create_default_context(cafile=certificate[0])
    return aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=context))


def shown(error: BaseException) -> str:
    """The error with its causes: what a log of the traceback shows."""
    return "".join(traceback.format_exception(error))


# -- the WebSocket ---------------------------------------------------------------------


@pytest.mark.parametrize("status", STATUSES)
@pytest.mark.parametrize("where", WHERE)
def test_the_websocket_request_follows_no_redirect_on_a_session_of_the_callers(
    where: str, status: int, origin: Origin, certificate: tuple[str, str], tmp_path: Any
) -> None:
    origin.where, origin.status = where, status

    async def exercise() -> list[ThalovantConnectionError]:
        caught = []
        async with trusting(certificate) as session:
            transport = AsyncHiveMindWSSTransport(
                hub(origin), useragent=USERAGENT, noise_state_dir=str(tmp_path), session=session
            )
            for _ in range(2):  # a failed connection like another: it can be tried again
                with pytest.raises(ThalovantConnectionError, match="answered with a redirect") as refused:
                    await transport.connect()
                caught.append(refused.value)
            await transport.aclose()
            assert not session.closed
        return caught

    for error in asyncio.run(exercise()):
        assert type(error) is ThalovantConnectionError
        assert worth_waiting_for(error)
        for secret in (ACCESS_KEY, AUTHORIZATION[:16], origin.named):
            assert secret not in shown(error)
    # Each attempt asked the hub's address once, with the key, and nothing else anywhere.
    assert origin.paths() == ["/", "/"]
    assert [parse_qs(urlsplit(asked.path).query) for asked in origin.asked] == [{"authorization": [AUTHORIZATION]}] * 2
    assert not origin.contacted()


@pytest.mark.parametrize("where", ["another host", "the same host"])
def test_a_ws_link_to_this_computer_follows_no_redirect_either(where: str, plain_origin: Origin, tmp_path: Any) -> None:
    plain_origin.where = where

    async def exercise() -> ThalovantConnectionError:
        async with aiohttp.ClientSession() as session:
            transport = AsyncHiveMindWSSTransport(
                hub(plain_origin), useragent=USERAGENT, noise_state_dir=str(tmp_path), session=session
            )
            with pytest.raises(ThalovantConnectionError, match="answered with a redirect") as refused:
                await transport.connect()
            await transport.aclose()
        return refused.value

    error = asyncio.run(exercise())
    for secret in (ACCESS_KEY, AUTHORIZATION[:16], plain_origin.named):
        assert secret not in shown(error)
    assert plain_origin.paths() == ["/"]
    assert not plain_origin.contacted()


def test_the_blocking_websocket_transport_refuses_it_as_well(
    origin: Origin, certificate: tuple[str, str], tmp_path: Any
) -> None:
    """The blocking transport runs the asyncio one on a loop of its own, and the session must be made there."""
    transport = HiveMindWSSTransport(hub(origin), useragent=USERAGENT, noise_state_dir=str(tmp_path))

    async def make() -> aiohttp.ClientSession:
        return trusting(certificate)

    session = transport._run(make())
    transport._external_session = session
    try:
        with pytest.raises(ThalovantConnectionError, match="answered with a redirect") as refused:
            transport.connect()
        assert not session.closed
    finally:
        transport.disconnect()
        transport._run(session.close())
    for secret in (ACCESS_KEY, AUTHORIZATION[:16], origin.named):
        assert secret not in shown(refused.value)
    assert origin.paths() == ["/"]
    assert not origin.contacted()


def test_the_session_is_used_as_the_caller_made_it_and_left_as_it_was(
    origin: Origin, certificate: tuple[str, str], tmp_path: Any
) -> None:
    """Its headers, its traces and its TLS apply to the upgrade, and its own requests still follow redirects."""
    origin.where = "the same host"
    started: list[str] = []

    async def on_start(_session: Any, _context: Any, params: Any) -> None:
        started.append(params.url.path)

    async def exercise() -> None:
        trace = aiohttp.TraceConfig()
        trace.on_request_start.append(on_start)
        connector = aiohttp.TCPConnector(ssl=ssl.create_default_context(cafile=certificate[0]))
        async with aiohttp.ClientSession(
            connector=connector, headers={"X-Appelant": "atelier"}, trace_configs=[trace]
        ) as session:
            transport = AsyncHiveMindWSSTransport(
                hub(origin), useragent=USERAGENT, noise_state_dir=str(tmp_path), session=session
            )
            with pytest.raises(ThalovantConnectionError, match="answered with a redirect"):
                await transport.connect()
            await transport.aclose()
            assert origin.paths() == ["/"]
            assert origin.asked[0].headers["x-appelant"] == "atelier"
            assert started == ["/"]

            assert session.trace_configs == [trace]
            assert session.connector is connector
            assert "request" not in vars(session) and "_request" not in vars(session)
            assert not session.closed
            # A request of the caller's on the same session is still the caller's: it goes round
            # this server's redirect until aiohttp has had enough.
            with pytest.raises(aiohttp.TooManyRedirects):
                await session.get(f"https://127.0.0.1:{origin.port}/la-sienne")
            assert origin.paths()[1:3] == ["/la-sienne", "/ailleurs"]

    asyncio.run(exercise())


def test_a_hub_is_reached_on_a_session_of_the_callers(tmp_path: Any) -> None:
    """The upgrade, the Noise handshake and a question, through the same path that refuses redirects."""

    async def exercise() -> None:
        running = FakeHub()
        running.responder = speak_back
        await running.start()
        try:
            async with aiohttp.ClientSession() as session:
                client = AsyncThalovantClient(
                    running.identity(running.register()),
                    noise_state_dir=str(tmp_path / "noise"),
                    reply_settle_seconds=0.05,
                    session=session,
                )
                try:
                    reply = await client.ask("bonjour de Zoé", timeout=5)
                    assert reply.text == "You said bonjour de Zoé"
                finally:
                    await client.close()
                assert not session.closed
        finally:
            await running.stop()

    asyncio.run(exercise())


def test_the_stand_in_turns_redirects_off_and_answers_as_the_session() -> None:
    asked: list[tuple[str, dict[str, Any]]] = []

    class Session:
        timeout = 12.5

        def request(self, method: str, url: str, **options: Any) -> str:
            asked.append(("request", options))
            return "answer"

        def _request(self, method: str, url: str, **options: Any) -> str:
            asked.append(("_request", options))
            return "answer"

    stand_in = _RedirectsOff(Session())
    assert not stand_in.asked
    assert stand_in.timeout == 12.5
    assert stand_in.request("GET", "wss://hub.example.test/", allow_redirects=True, headers={}) == "answer"
    assert stand_in.asked
    assert stand_in._request("GET", "wss://hub.example.test/") == "answer"
    assert asked == [("request", {"allow_redirects": False, "headers": {}}), ("_request", {"allow_redirects": False})]


def test_without_aiohttps_connect_routine_nothing_is_sent(
    plain_origin: Origin, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An aiohttp that lost the routine the refusal goes through: the session is not used at all."""
    monkeypatch.delattr(aiohttp.ClientSession, "_ws_connect")

    async def exercise() -> ThalovantConnectionError:
        async with aiohttp.ClientSession() as session:
            transport = AsyncHiveMindWSSTransport(
                hub(plain_origin), useragent=USERAGENT, noise_state_dir=str(tmp_path), session=session
            )
            with pytest.raises(ThalovantConnectionError, match="cannot refuse a redirect") as refused:
                await transport.connect()
            await transport.aclose()
        return refused.value

    error = asyncio.run(exercise())
    assert ACCESS_KEY not in shown(error) and AUTHORIZATION[:16] not in shown(error)
    assert plain_origin.asked == []


def test_a_socket_opened_without_the_refusal_is_closed_and_not_used(
    plain_origin: Origin, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An aiohttp whose routine no longer sends through the session's ``request``."""
    closed: list[bool] = []

    class Socket:
        async def close(self) -> None:
            closed.append(True)

    async def another_way(_session: Any, _url: str, **_options: Any) -> Socket:
        return Socket()

    monkeypatch.setattr(aiohttp.ClientSession, "_ws_connect", another_way)

    async def exercise() -> None:
        async with aiohttp.ClientSession() as session:
            transport = AsyncHiveMindWSSTransport(
                hub(plain_origin), useragent=USERAGENT, noise_state_dir=str(tmp_path), session=session
            )
            with pytest.raises(ThalovantConnectionError, match="without the SDK's refusal of redirects"):
                await transport.connect()
            assert not transport.is_connected()
            await transport.aclose()

    asyncio.run(exercise())
    assert closed == [True]


# -- HTTPS polling ---------------------------------------------------------------------


@pytest.mark.parametrize("where", WHERE)
def test_https_polling_follows_no_redirect_on_a_session_of_the_callers(
    where: str, origin: Origin, certificate: tuple[str, str]
) -> None:
    origin.where = where
    origin.status = 307  # the one that repeats the request as it was

    async def exercise() -> ThalovantConnectionError:
        async with trusting(certificate) as session:
            transport = AsyncHiveMindHTTPTransport(hub(origin), useragent=USERAGENT, session=session)
            with pytest.raises(ThalovantConnectionError, match="redirected the request") as refused:
                await transport._new_carrier().request("/connect", method="POST")
            assert not session.closed
        return refused.value

    error = asyncio.run(exercise())
    for secret in (ACCESS_KEY, AUTHORIZATION[:16], origin.named):
        assert secret not in shown(error)
    assert origin.paths() == ["/connect"]
    assert parse_qs(urlsplit(origin.asked[0].path).query) == {"authorization": [AUTHORIZATION]}
    assert not origin.contacted()


# -- the API ---------------------------------------------------------------------------


def _api_refused(origin: Origin, credential: str, error: ThalovantAPIError) -> None:
    """The API was asked once, with the credential, and a redirect took it nowhere."""
    assert error.status_code == origin.status
    for secret in (TOKEN, PASSWORD, origin.named):
        assert secret not in shown(error)
    assert len(origin.asked) == 1
    if credential == "token":
        assert origin.asked[0].headers["authorization"] == f"Bearer {TOKEN}"
    else:
        assert PASSWORD.encode() in origin.asked[0].body
    assert not origin.contacted()


@pytest.mark.parametrize("where", WHERE)
@pytest.mark.parametrize("credential", ["token", "password"])
def test_the_blocking_api_client_follows_no_redirect_on_a_requests_session(
    credential: str, where: str, origin: Origin, certificate: tuple[str, str]
) -> None:
    origin.where = where
    origin.status = 302 if credential == "token" else 307  # 307 repeats the body, and the password in it
    with requests.Session() as session:
        session.verify = certificate[0]
        api = ThalovantControlPlane(
            f"https://127.0.0.1:{origin.port}", access_token=TOKEN if credential == "token" else None, session=session
        )
        try:
            with pytest.raises(ThalovantAPIError, match="redirects are disabled") as refused:
                if credential == "token":
                    api.list_hubs()
                else:
                    api.login("zoe.berube@example.invalid", PASSWORD)
        finally:
            api.close()
        # The session is the caller's: it would still follow thirty of them.
        assert session.max_redirects == requests.models.DEFAULT_REDIRECT_LIMIT
    _api_refused(origin, credential, refused.value)


@pytest.mark.parametrize("where", WHERE)
@pytest.mark.parametrize("credential", ["token", "password"])
def test_the_asyncio_api_client_follows_no_redirect_on_an_aiohttp_session(
    credential: str, where: str, origin: Origin, certificate: tuple[str, str]
) -> None:
    origin.where = where
    origin.status = 302 if credential == "token" else 307

    async def exercise() -> ThalovantAPIError:
        async with trusting(certificate) as session:
            api = AsyncThalovantControlPlane(
                f"https://127.0.0.1:{origin.port}",
                access_token=TOKEN if credential == "token" else None,
                session=session,
            )
            with pytest.raises(ThalovantAPIError, match="redirects are disabled") as refused:
                if credential == "token":
                    await api.list_hubs()
                else:
                    await api.login("zoe.berube@example.invalid", PASSWORD)
            await api.aclose()
            assert not session.closed
        return refused.value

    _api_refused(origin, credential, asyncio.run(exercise()))
