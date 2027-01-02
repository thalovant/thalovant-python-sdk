"""The HiveMind data plane on asyncio: one authenticated connection to a hub.

Two carriers bring the same negotiation to a hub: a WebSocket, and HTTPS
polling for networks that refuse WebSockets. Either way the hub says HELLO
in the clear, offers its Noise patterns, and after the handshake every frame
in both directions is a Noise transport message; see
:class:`thalovant._noise_runtime.NoiseClientProtocol`.

These classes are the implementation. ``thalovant.transport`` keeps the
synchronous classes of the same names, and the clients drive these directly.
Everything here runs on one event loop and must be called from it.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import copy
import json
import logging
import os
import re
import sys
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from typing import TYPE_CHECKING

from thalovant._cleartext import check_cleartext

from . import _aiohttp
from ._loop import OffLoop, spawn
from ._question import SEND_GATE, SendGate
from ._wire import BusMessage, HiveMessage, binary_kind_name
from .errors import (
    ThalovantClientKeyRejectedError,
    ThalovantConnectionError,
    ThalovantHubKeyChangedError,
    ThalovantHubRefusedError,
    ThalovantRuntimeError,
    ThalovantTimeoutError,
    _NotSentError,
)
from .events import ThalovantBinary, _runtime_bus_context
from .identity import ThalovantIdentity
from .models import ThalovantConnectionInfo, ThalovantHealth

if TYPE_CHECKING:  # pragma: no cover - typing only
    import ssl

    import aiohttp

    from ._noise_runtime import NoiseClientProtocol

__all__ = [
    "AsyncHiveMindHTTPTransport",
    "AsyncHiveMindTransport",
    "AsyncHiveMindWSSTransport",
    "HIVE_DISPATCHED",
    "redact_error_text",
]

log = logging.getLogger("thalovant.transport")

_SESSION_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,128}")
_URL_QUERY_RE = re.compile(r"\?\S+")

#: Hive frame kinds handed to ``on_hive_message`` subscribers. ``query`` and
#: ``cascade`` are this client's own request/response traffic; the five after
#: them belong to the mesh.
HIVE_DISPATCHED = frozenset(
    {"query", "cascade", "broadcast", "propagate", "escalate", "intercom", "rendezvous"}
)

#: The close codes (RFC 6455) a hub turns credentials away with: no status
#: at all (1005) for an access key it does not know and after a Noise abort,
#: 1008 for a malformed authorization, and 1000 from hubs that close
#: politely. Anything else -- 1001, 1011, 1013, a socket that ended with no
#: close frame at all (1006) -- is the hub's trouble or the network's, not a
#: verdict on the credentials. Only a close before the link is established
#: counts: during the handshake, or within REFUSAL_SETTLE_MS after it, and
#: then only while the hub has sent nothing that authenticates. A frame that
#: decrypts under the new session's keys shows the hub accepted this client's
#: key -- a hub refuses a key before it sends anything -- so a close after one
#: is a drop, as it is after the window. ``link-keeping-vectors.json`` holds
#: every SDK to this.
REFUSAL_CLOSE_CODES = frozenset({1000, 1005, 1008})
#: How long after the handshake a close is still the hub's answer to it. A
#: hub that does not know a client's static key says so only by closing
#: right after the handshake.
REFUSAL_SETTLE_MS = 750
#: How late a transport may learn a close's code and still have it count.
#: Some (URLSession) report that the socket closed before they report how.
CLOSE_CODE_GRACE_MS = 250
#: Turns of the event loop between the end of the refusal window and
#: believing a link that is still up. When the window's timer runs, a close
#: that reached the socket in time has been taken off it in that same turn,
#: or is in the next, but the task that reads it has not run yet: the socket
#: hands it over in one to three turns. Counted in turns, not in time, so
#: that a program holding the loop only delays the count and never lets it
#: pass the reader.
_READER_TURNS = 8
#: The longest settle() waits for a verdict, whatever happens: the refusal
#: window, plus the ten seconds a socket may take to hand over a close it has
#: begun to answer (``ws_close``). Reaching it is an error, never acceptance.
_VERDICT_WAIT_LIMIT_S = REFUSAL_SETTLE_MS / 1000 + 10.0
_NO_STATUS = 1005


def close_refuses(
    code: int | None,
    *,
    closed_after_handshake_ms: int | None = None,
    code_late_ms: int = 0,
    after_authenticated_frame: bool = False,
) -> bool:
    """Whether a close is the hub refusing the credentials rather than a drop.

    *code* is the RFC 6455 close code, ``None`` when the socket ended without
    one. *closed_after_handshake_ms* is when the close happened, counted from
    the end of the handshake, or ``None`` for a close during it: its own time
    decides, not when the transport reported it. *code_late_ms* is how long
    after the close the transport learnt the code.
    *after_authenticated_frame* is whether the hub had sent a frame that
    decrypted under the session's keys before it closed: then it had accepted
    the credentials, and the close is a drop.
    """
    if after_authenticated_frame:
        return False
    if code is None or code not in REFUSAL_CLOSE_CODES or code_late_ms > CLOSE_CODE_GRACE_MS:
        return False
    return closed_after_handshake_ms is None or closed_after_handshake_ms <= REFUSAL_SETTLE_MS


class _Verdict:
    """What the hub made of one session, kept for whoever waits on that session.

    A send holds the verdict of the session it wrote on, so a redial or a
    disconnect that moves the transport on meanwhile changes neither what
    the send is told nor when it is woken.
    """

    __slots__ = ("accepted", "after_xx", "refusal", "settled")

    def __init__(self, *, after_xx: bool) -> None:
        #: Whether the session's handshake was XX: a refusal of it is then
        #: the hub refusing this client's own key. Kept here because the
        #: transport's protocol is reset by the next dial.
        self.after_xx = after_xx
        #: Set once the hub is known to hold the session, or the session is over.
        self.settled = asyncio.Event()
        #: Whether the hub is known to have held it.
        self.accepted = False
        #: The hub's refusal, when the session ended as one before that.
        self.refusal: ThalovantHubRefusedError | None = None


def refusal_after_handshake(transport: Any, *, key_rejected: bool | None = None) -> ThalovantHubRefusedError:
    """What to raise when *transport*'s hub closed a link it had just authenticated.

    *key_rejected* says whether that link's handshake was XX, for a session
    other than the transport's last; by default the transport's own record.

    A hub that closes the moment an XX handshake ends, before it sends
    anything, has refused this client's own static key: hivemind-core pins
    the first key a connection presents and aborts on any other ("client
    Noise static key contradicts pinned key"). XX cannot recover from that,
    so it is :class:`ThalovantClientKeyRejectedError`, naming the folder
    this client's key is in and where another program reading the same
    identity would keep its own. After KK -- which the hub could only
    complete with the key it pinned -- the same close is an ordinary refusal.
    """
    if key_rejected is None:
        key_rejected = bool(getattr(transport, "closed_key_rejected", False))
    if not key_rejected:
        return ThalovantHubRefusedError(
            "The hub closed the link right after the handshake: it does not accept these credentials, or not yet."
        )
    used, other = key_folders(transport)
    elsewhere = (
        f" Another program that reads the same identity may keep its key in {other}, and the hub may have pinned that one."
        if other else ""
    )
    return ThalovantClientKeyRejectedError(
        "The hub refused this client's Noise key: it pinned a different key for this connection when it first "
        f"connected. This client's key is in {used}.{elsewhere} A new handshake cannot fix this. Re-pair, or share "
        "the key folder: point every program that uses this identity at the folder holding the key the hub trusts "
        "(noise_state_dir; hub.noise_state_dir in thalovant-voice).",
        key_folder=used,
        other_key_folder=other,
    )


def _key_rejected_again(error: ThalovantClientKeyRejectedError) -> ThalovantClientKeyRejectedError:
    """The same verdict as a new error, for a connect to raise from the original."""
    return ThalovantClientKeyRejectedError(
        str(error), key_folder=error.key_folder, other_key_folder=error.other_key_folder
    )


def key_folders(transport: Any) -> tuple[str | None, str | None]:
    """The folder *transport*'s key is in, and the other likely one for the same identity."""
    from ._noise_runtime import identity_state_dir, legacy_state_dir

    protocol = getattr(transport, "_protocol", None)
    store = getattr(protocol, "store", None)
    path = getattr(getattr(store, "IDENTITY_FILE", None), "path", None)
    if not isinstance(path, str):
        return None, None
    used = Path(path).parent
    candidates = [identity_state_dir(getattr(transport, "identity", None)), legacy_state_dir()]
    for candidate in candidates:
        if candidate is not None and os.path.abspath(candidate) != os.path.abspath(used):
            return str(used), str(candidate)
    return str(used), None


#: A Noise transport message is at most 64 KiB; a WebSocket frame bigger than
#: this is not one.
_MAX_FRAME = 256 * 1024
#: The WebSocket keepalive: a ping this often, and the link is dropped when
#: its pong has not come back within half of it.
WSS_HEARTBEAT_SECONDS = 20.0

Handler = Callable[[Any], Any]


def check_session_id(session_id: str | None) -> str | None:
    """A caller's own hub session id, refused when a hub could not use it as a name."""
    if session_id is None:
        return None
    # "default" is the hub's own session, and "::" separates the parts of the
    # name a hub files the connection under.
    if not isinstance(session_id, str) or session_id == "default" or not _SESSION_ID_RE.fullmatch(session_id):
        raise ValueError(
            "A hub session id is 1 to 128 ASCII letters, digits, dots, hyphens or underscores, and not 'default'."
        )
    return session_id


def _hello(session_id: str, site_id: str | None) -> dict[str, Any]:
    from ._noise_runtime import hello_message

    return hello_message(session_id, site_id)


def _aio() -> Any:
    """aiohttp, imported the first time a connection needs it: ``import thalovant`` stays light."""
    import aiohttp

    return aiohttp


def redact_error_text(error: object) -> str:
    """An error for humans, with any URL query -- which carries the access key -- cut."""
    return _URL_QUERY_RE.sub("?<redacted>", str(error))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _elapsed_ms(start: float, end: float) -> float:
    return round(max(0.0, end - start) * 1000, 3)


class _Closed(Exception):
    """The carrier closed; ``refused`` says whether that is a verdict."""

    def __init__(self, code: int | None, *, refused: bool) -> None:
        super().__init__(f"closed ({code})")
        self.code = code
        self.refused = refused


class _TrustFileError(ThalovantConnectionError):
    """``ca_file`` could not be loaded; raised as it is, so the caller reads which file."""


def _load_ca_file(ca_file: str) -> ssl.SSLContext:
    """The TLS context for *ca_file*, or :class:`_TrustFileError` saying what is wrong with it."""
    try:
        return _aiohttp.ca_file_context(ca_file)
    except (OSError, ValueError) as err:
        # Not chained: the message already names the file and the kind of failure.
        raise _TrustFileError(
            f"Could not load ca_file {ca_file!r} ({type(err).__name__}): "
            "it must be a readable PEM bundle of CA certificates."
        ) from None


class _RedirectedError(ThalovantConnectionError):
    """The hub's address answered the WebSocket request with a redirect, which was not followed."""


class _RedirectsNotRefusedError(ThalovantConnectionError):
    """aiohttp gave the SDK no way to refuse a redirect on the caller's session, so it was not used."""


def _refusing_redirects() -> aiohttp.TraceConfig:
    """For a session of the SDK's: a redirect it would follow raises :class:`_RedirectedError`.

    The URL of the WebSocket request holds the access key, and a redirect that
    repeats it can lead off TLS or to another host. ``ws_connect`` has no
    option to refuse one. aiohttp announces a redirect before it reads where
    it leads, so nothing is looked up or sent there. A session of the
    caller's is given no trace: see :func:`_open_websocket`.
    """
    trace: aiohttp.TraceConfig = _aio().TraceConfig()

    async def refuse(_session: Any, _context: Any, redirect: Any) -> None:
        """Drop the answer's connection and stop the request."""
        redirect.response.close()
        raise _RedirectedError(_REDIRECT_REFUSED)

    trace.on_request_redirect.append(refuse)
    return trace


#: What a refused redirect says. Without the address it names: that can repeat the access key.
_REDIRECT_REFUSED = "the address answered with a redirect, which is not followed. Use the hub's own address."


class _RedirectsOff:
    """Stands in for a session of the caller's while aiohttp opens a WebSocket on it.

    ``ClientSession.ws_connect`` has no option to refuse a redirect: it sends
    its one request through the session's ``request``, which follows them.
    aiohttp's connect routine is therefore run on this object in the
    session's place. It answers every attribute from the session and adds
    ``allow_redirects=False`` to that request. The session is not changed,
    and what it was made with -- connector, proxy, headers, cookies, traces --
    applies as before.
    """

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self._session = session
        #: Whether aiohttp sent its request through this object.
        self.asked = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._session, name)

    def request(self, method: str, url: Any, **options: Any) -> Any:
        """The session's ``request``, with redirects off."""
        options["allow_redirects"] = False
        self.asked = True
        return self._session.request(method, url, **options)

    def _request(self, method: str, url: Any, **options: Any) -> Any:
        """The same for the routine ``request`` wraps, should aiohttp call that one."""
        options["allow_redirects"] = False
        self.asked = True
        return self._session._request(method, url, **options)


async def _open_websocket(session: Any, url: str, **options: Any) -> aiohttp.ClientWebSocketResponse:
    """``session.ws_connect(url, **options)`` that follows no redirect, whoever made the session.

    A session of the caller's gets no trace of the SDK's, so the refusal is
    asked for on the request itself (:class:`_RedirectsOff`). A redirect then
    comes back as the answer to the upgrade, which aiohttp raises as a
    ``WSServerHandshakeError`` with its status; nothing is looked up or sent
    at the address it names.
    """
    base = _aio().ClientSession
    if not isinstance(session, base):
        # Not aiohttp's: how it sends is its own.
        return cast("aiohttp.ClientWebSocketResponse", await session.ws_connect(url, **options))
    connect = getattr(base, "_ws_connect", None)
    if connect is None:
        # Before anything is sent: the key is in the URL.
        raise _RedirectsNotRefusedError(
            "this version of aiohttp cannot refuse a redirect on a session you pass in. "
            "Let the SDK make the session, or report this."
        )
    stand_in = _RedirectsOff(session)
    ws = cast("aiohttp.ClientWebSocketResponse", await connect(stand_in, url, **options))
    if not stand_in.asked:
        # aiohttp reached the network some other way, so nothing refused a redirect.
        with contextlib.suppress(Exception):
            await ws.close()
        raise _RedirectsNotRefusedError(
            "this version of aiohttp opened the WebSocket without the SDK's refusal of redirects. "
            "Let the SDK make the session, or report this."
        )
    return ws


class AsyncHiveMindTransport:
    """One hub connection, reconnectable, with subscriptions that outlive it.

    TLS: certificates are checked against the public authorities by default.
    ``ca_file`` (a PEM bundle) checks against a private CA instead, and is the
    way to reach a self-hosted hub. ``self_signed=True`` checks nothing -- a
    last resort, warned about on every connection. ``allow_cleartext`` lets
    the WebSocket carrier dial ``ws://`` beyond loopback; see
    :mod:`thalovant._cleartext`.

    Subclasses supply the carrier. Subscribers are called on the loop; a
    subscriber that raises is logged and does not cost the others their
    message or the connection.
    """

    #: Named in errors and phases: "WSS" or "HTTP".
    carrier_name = "WSS"
    handshake_timeout_message = "HiveMind WSS handshake timed out."

    def __init__(
        self,
        identity: ThalovantIdentity,
        *,
        useragent: str,
        connect_timeout: float = 4.0,
        handshake_timeout: float = 20.0,
        send_timeout: float = 8.0,
        noise_state_dir: str | None = None,
        self_signed: bool = False,
        session: aiohttp.ClientSession | None = None,
        session_id: str | None = None,
        allow_cleartext: bool = False,
        ca_file: str | None = None,
        **_: Any,
    ) -> None:
        ca_file = _aiohttp.checked_ca_file(ca_file)
        if self_signed and ca_file is not None:
            raise ValueError(
                "Give ca_file or self_signed=True, not both: ca_file checks the hub's certificate "
                "against your CA, self_signed=True checks nothing."
            )
        self.identity = identity
        self.useragent = useragent
        self.connect_timeout = connect_timeout
        self.handshake_timeout = handshake_timeout
        self.send_timeout = send_timeout
        self.noise_state_dir = noise_state_dir
        self.self_signed = self_signed
        #: Whether ``ws://`` may be dialled to a host that is not loopback.
        self.allow_cleartext = bool(allow_cleartext)
        #: A PEM bundle of CA certificates to check the hub's certificate
        #: against, instead of the public authorities.
        self.ca_file = ca_file
        self._ca_context: ssl.SSLContext | None = None
        self._external_session = session
        self._own_session: aiohttp.ClientSession | None = None
        self._protocol: NoiseClientProtocol | None = None
        self._carrier: Any = None
        self._reader: asyncio.Task[None] | None = None
        self._generation = 0
        self._connecting = False
        self._closing = False
        self._transport_connected = False
        self._failed_cleanup: tuple[Any, BaseException] | None = None
        self._last_error: BaseException | None = None
        self._send_lock: asyncio.Lock | None = None
        self._attempt_task: asyncio.Future[None] | None = None
        self._attempt_stopped: asyncio.Future[None] | None = None
        self._connect_started = 0.0
        self._transport_opened = 0.0
        self._connection_info = ThalovantConnectionInfo()
        #: The caller's session id, kept for every connection; None for a new
        #: one each time. A hub files a connection under the client's name and
        #: this, and sends what it has to say later to exactly that.
        self.lasting_session_id = check_session_id(session_id)
        self.session_id = self.lasting_session_id or self._new_session_id()
        self._bus_handlers: dict[str, list[Handler]] = {}
        self._hive_handlers: dict[str, list[Handler]] = {}
        self._binary_handlers: list[Handler] = []
        #: Set whenever the live connection ends, so a waiter need not poll.
        self.stopped = asyncio.Event()
        self.stopped.set()
        #: The loop this transport runs on, once it has run on one.
        self.owner_loop: asyncio.AbstractEventLoop | None = None
        #: Whether the hub closed the last session the way it refuses
        #: credentials (REFUSAL_CLOSE_CODES). A hub that does not know
        #: a client's static key says so only by closing right after the
        #: handshake, so a caller that just connected can tell it from a drop.
        self.closed_refused = False
        #: Whether that refusal came right after an XX handshake completed:
        #: the hub refusing this client's own key (see refusal_after_handshake).
        self.closed_key_rejected = False
        #: Set once the hub is known to hold the live session, which the end
        #: of the handshake alone does not say; see settle().
        self.accepted = asyncio.Event()
        self._settle_timer: asyncio.Handle | None = None
        #: The hub's verdict on the session last opened; None while a dial
        #: has not finished its handshake.
        self._verdict: _Verdict | None = None

    # -- identity of the connection -------------------------------------------

    @staticmethod
    def _new_session_id() -> str:
        return f"thalovant-python-{uuid.uuid4().hex}"

    def session_token(self) -> int:
        """Changes exactly when a new underlying session opens."""
        return self._generation

    def _pin_id(self) -> str:
        raise NotImplementedError

    def _ssl(self) -> Any:
        """``ssl=`` for one request: a caller's session keeps its own TLS settings.

        ``ca_file`` decides on either session; the handshake loads it off the
        loop first, once for each connection.
        """
        if self.self_signed:
            return False
        if self.ca_file is not None:
            if self._ca_context is None:
                self._ca_context = _load_ca_file(self.ca_file)
            return self._ca_context
        if self._external_session is not None:
            return True
        return _aiohttp.client_ssl()

    def _tls_host(self) -> str | None:
        """The host whose certificate this carrier checks; ``None`` when it uses no TLS."""
        return None

    def _warn_unverified(self) -> None:
        """Say, once for each connection, that nothing checks the hub's certificate."""
        if not self.self_signed:
            return
        host = self._tls_host()
        if host is None:
            return
        log.warning(
            "TLS certificate checks are off for the hub connection to %s (self_signed=True): "
            "anyone on the network path can pose as the hub. Prefer ca_file, which checks the "
            "certificate against your own CA.",
            host,
        )

    def _http_session(self) -> aiohttp.ClientSession:
        if self._external_session is not None:
            return self._external_session
        if self._own_session is None or self._own_session.closed:
            self._own_session = _aiohttp.new_session(
                tls=self._ssl(), cookie_jar=_aio().DummyCookieJar(), trace_configs=[_refusing_redirects()]
            )
        return self._own_session

    async def aclose(self) -> None:
        """Retire the connection and the HTTP session the SDK opened for it."""
        with contextlib.suppress(Exception):
            await self.disconnect()
        await self.release_session()

    async def release_session(self) -> None:
        """Close the HTTP session the SDK opened, if no connection is using it.

        The SDK's own session lives as long as one connection: a new one is
        made for the next. Cookies that matter -- the HTTP replica an admission
        belongs to -- are kept on the transport, not in the session.
        """
        if self._transport_connected or self._connecting or self._closing:
            return
        await self._close_owned_session()

    async def _close_owned_session(self) -> None:
        session, self._own_session = self._own_session, None
        if session is not None and not session.closed:
            with contextlib.suppress(Exception):
                await session.close()

    # -- subscriptions ------------------------------------------------------------
    #
    # Bus and hive subscriptions belong to one session, as they did when each
    # session was a new upstream client: a new session starts with none, and
    # the client re-registers what it wants when the session token changes.
    # Binary subscribers belong to the transport and survive a reconnect.

    def _require_session(self) -> None:
        if self._carrier is None:
            raise ThalovantConnectionError(f"HiveMind {self.carrier_name} transport is not connected.")

    def on_mycroft(self, event_name: str, handler: Handler) -> None:
        self._require_session()
        self._bus_handlers.setdefault(event_name, []).append(handler)

    def remove_mycroft(self, event_name: str, handler: Handler) -> None:
        # Cleanup may already have detached the session. Unsubscribing then
        # must not mask the original failure with a connection error.
        self._bus_handlers[event_name] = [
            entry for entry in self._bus_handlers.get(event_name, []) if entry is not handler
        ]

    def on_hive_message(self, msg_type: str, handler: Handler) -> None:
        self._require_session()
        self._hive_handlers.setdefault(msg_type, []).append(handler)

    def remove_hive_message(self, msg_type: str, handler: Handler) -> None:
        self._hive_handlers[msg_type] = [
            entry for entry in self._hive_handlers.get(msg_type, []) if entry is not handler
        ]

    def on_binary(self, handler: Handler) -> None:
        self._binary_handlers.append(handler)

    def remove_binary(self, handler: Handler) -> None:
        self._binary_handlers = [entry for entry in self._binary_handlers if entry is not handler]

    def _deliver(self, message: HiveMessage) -> None:
        kind = message.msg_type
        if kind == "hello":
            return
        if kind == "bus" and isinstance(message.payload, BusMessage):
            self._deliver_bus(message.payload)
        elif (
            kind == "broadcast"
            and isinstance(message.payload, HiveMessage)
            and message.payload.msg_type == "bus"
            and isinstance(message.payload.payload, BusMessage)
            and message.target_site_id
            and message.target_site_id == self.identity.site_id
        ):
            # A master's broadcast aimed at this site is taken in like BUS.
            self._deliver_bus(message.payload.payload)
        elif kind == "bin":
            payload = bytes(message.payload) if isinstance(message.payload, (bytes, bytearray)) else b""
            name = binary_kind_name(message.bin_type)
            for handler in tuple(self._binary_handlers):
                # A frame each: one subscriber editing ``metadata`` must not
                # hand the next a value the hub never sent.
                self._call(handler, ThalovantBinary(name, payload, dict(message.metadata)))
            return
        for handler in tuple(self._hive_handlers.get(kind, ())):
            self._call(handler, message)

    def _deliver_bus(self, payload: BusMessage) -> None:
        receive_bus(payload)
        for handler in tuple(self._bus_handlers.get(payload.msg_type, ())):
            self._call(handler, payload)

    @staticmethod
    def _call(handler: Handler, value: Any) -> None:
        if type(handler) is OffLoop:
            handler.post(value)
            return
        try:
            result = handler(value)
            if asyncio.iscoroutine(result):
                spawn(result, "A subscriber raised; continuing.")
        except Exception:
            log.exception("A subscriber raised; continuing.")

    # -- state ------------------------------------------------------------------------

    def connection_info(self) -> ThalovantConnectionInfo:
        return self._connection_info

    def is_connected(self) -> bool:
        carrier = self._carrier
        protocol = self._protocol
        return bool(
            carrier is not None
            and self._transport_connected
            and protocol is not None
            and protocol.ready
            and carrier.alive()
        )

    def last_error(self) -> BaseException | None:
        return self._last_error

    def healthcheck(self) -> ThalovantHealth:
        carrier = self._carrier
        connected = bool(carrier is not None and self._transport_connected and carrier.open_ok())
        handshake = bool(connected and self._protocol is not None and self._protocol.ready)
        alive = bool(connected and carrier is not None and carrier.alive())
        error = self._last_error
        return ThalovantHealth(
            connected=connected,
            handshake_complete=handshake,
            transport_alive=alive,
            last_error=redact_error_text(error) if error else None,
            connection=self._connection_info,
        )

    def _begin_connection(self) -> None:
        self._last_error = None
        self._connect_started = time.monotonic()
        self._transport_opened = 0.0
        self._connection_info = ThalovantConnectionInfo(phase="connecting", started_at=_utc_now())

    def _mark_transport_open(self, *, socket: bool) -> None:
        if self._transport_opened:
            return
        self._transport_opened = time.monotonic()
        open_ms = _elapsed_ms(self._connect_started, self._transport_opened)
        self._connection_info = ThalovantConnectionInfo(
            phase="handshake",
            started_at=self._connection_info.started_at,
            transport_open_ms=open_ms,
            socket_open_ms=open_ms if socket else self._connection_info.socket_open_ms,
        )

    def _complete_handshake(self) -> None:
        now = time.monotonic()
        opened = self._transport_opened or self._connect_started or now
        started = self._connect_started or opened
        self._connection_info = ThalovantConnectionInfo(
            phase="ready",
            started_at=self._connection_info.started_at,
            connected_at=_utc_now(),
            transport_open_ms=self._connection_info.transport_open_ms,
            socket_open_ms=self._connection_info.socket_open_ms,
            handshake_ms=_elapsed_ms(opened, now),
            connect_ms=_elapsed_ms(started, now),
        )

    def _fail_connection(self, error: BaseException) -> None:
        self._last_error = error
        started = self._connect_started or time.monotonic()
        self._connection_info = ThalovantConnectionInfo(
            phase="error",
            started_at=self._connection_info.started_at,
            transport_open_ms=self._connection_info.transport_open_ms,
            socket_open_ms=self._connection_info.socket_open_ms,
            handshake_ms=self._connection_info.handshake_ms,
            connect_ms=_elapsed_ms(started, time.monotonic()),
            last_error=redact_error_text(error),
        )

    def _mark_closed(self) -> None:
        info = self._connection_info
        self._connection_info = ThalovantConnectionInfo(
            phase="closed",
            started_at=info.started_at,
            connected_at=info.connected_at,
            transport_open_ms=info.transport_open_ms,
            socket_open_ms=info.socket_open_ms,
            handshake_ms=info.handshake_ms,
            connect_ms=info.connect_ms,
            last_error=info.last_error,
        )

    # -- lifecycle ------------------------------------------------------------------

    def _new_carrier(self) -> Any:
        raise NotImplementedError

    def _prepare(self) -> NoiseClientProtocol:
        """The negotiation's state machine, over the identity store. Runs off the loop."""
        _aio()
        if self._protocol is not None:
            return self._protocol
        from ._noise_runtime import NoiseClientProtocol, noise_identity

        return NoiseClientProtocol(
            store=noise_identity(self.noise_state_dir, identity=self.identity),
            pin_id=self._pin_id(),
            hello={},
            password=self.identity.password,
            access_key=self.identity.access_key,
        )

    def _connect_error(self, error: BaseException) -> BaseException:
        """What a failed connect raises, for this carrier."""
        raise NotImplementedError

    def _preflight(self) -> None:
        """Refuse an endpoint this transport cannot use, before anything starts."""

    def _own(self) -> None:
        """Bind this transport to the running loop, rebuilding what belongs to a loop."""
        loop = asyncio.get_running_loop()
        if self.owner_loop is loop:
            return
        previous = self.owner_loop
        if previous is not None and previous.is_running() and not previous.is_closed() and (
            self._carrier is not None or self._connecting or self._closing
        ):
            raise ThalovantConnectionError(
                "This transport is in use on another event loop; use one transport per loop."
            )
        self.owner_loop = loop
        stopped = asyncio.Event()
        if self.stopped.is_set():
            stopped.set()
        self.stopped = stopped
        accepted = asyncio.Event()
        if self.accepted.is_set():
            accepted.set()
        self.accepted = accepted
        verdict = self._verdict
        if verdict is not None:
            settled = asyncio.Event()
            if verdict.settled.is_set():
                settled.set()
            verdict.settled = settled
        self._send_lock = None
        if previous is not None and self._own_session is not None:
            self._own_session = None  # bound to the old loop; a new one is made on demand

    async def connect(self) -> None:
        """Connect and authenticate. One KK attempt that fails is followed at once by XX.

        A KK handshake that does not authenticate -- the hub closing on its
        first message, or its answer failing here -- means the password or the
        hub's key is not what was pinned, and only XX can say which: a wrong
        password is a refusal (:class:`ThalovantHubRefusedError`), a changed
        hub key a :class:`ThalovantHubKeyChangedError`. The XX attempt's
        outcome is the connect's.
        """
        try:
            await self._connect_once()
        except ThalovantHubRefusedError:
            protocol = self._protocol
            if protocol is None or not protocol.kk_failed or self._closing:
                raise
            log.debug("KK handshake refused; trying XX to tell a wrong password from a changed hub key")
            # The same connection, tried the other way: already warned about.
            await self._connect_once(announce=False)

    async def _connect_once(self, *, announce: bool = True) -> None:
        self._own()
        if self.is_connected():
            return
        self._preflight()
        if self._connecting or self._closing:
            raise ThalovantConnectionError("A connection lifecycle operation is already in progress.")
        if self._failed_cleanup is not None:
            raise ThalovantConnectionError(
                "Previous connection cleanup failed; retry disconnect before reconnecting."
            ) from None
        if announce:
            self._warn_unverified()
        self._connecting = True
        self._generation += 1
        generation = self._generation
        # A new dial has no verdict yet. The session before it keeps its own:
        # its reader settles that, with the refusal if it reads one.
        self._verdict = None
        old, self._carrier = self._carrier, None
        self._transport_connected = False
        self._bus_handlers = {}
        self._hive_handlers = {}
        self._begin_connection()
        # The attempt runs as a task of its own so that disconnect() can stop
        # it wherever it is -- in DNS, the TLS handshake, or waiting on a hub
        # that accepted the socket and never said HELLO.
        attempt = asyncio.ensure_future(self._attempt(old, generation))
        self._attempt_task = attempt
        try:
            await attempt
        except asyncio.CancelledError:
            if self._attempt_stopped is attempt:
                raise self._connect_error(
                    ThalovantConnectionError("Connection attempt was cancelled.")
                ) from None
            raise
        finally:
            if self._attempt_task is attempt:
                self._attempt_task = None
            if self._attempt_stopped is attempt:
                self._attempt_stopped = None

    async def _attempt(self, old: Any, generation: int) -> None:
        carrier = None
        try:
            if old is not None:
                self._closing = True
                try:
                    await self._close_carrier_once(old)
                finally:
                    self._closing = False
            self._check(generation)
            carrier = self._new_carrier()
            self._carrier = carrier
            loop = asyncio.get_running_loop()
            if self._protocol is None or "aiohttp" not in sys.modules:
                # The identity store reads its files, and the first connection
                # imports aiohttp: both off the loop.
                self._protocol = await loop.run_in_executor(None, self._prepare)
                self._check(generation)
            self.session_id = self.lasting_session_id or self._new_session_id()
            self._protocol.hello = _hello(self.session_id, self.identity.site_id)
            self._protocol.reset()
            self.closed_refused = False
            self.closed_key_rejected = False
            self._stop_settling()
            self.accepted.clear()
            await self._handshake(carrier, generation)
            self._check(generation)
            self._connecting = False
            self._transport_connected = True
            self._complete_handshake()
            verdict = self._begin_settling(carrier)
            self.stopped.clear()
            carrier.start()
            self._reader = asyncio.ensure_future(self._read(carrier, generation, verdict))
        except BaseException as exc:
            await self._abort_connection(carrier, generation, exc)
            if isinstance(exc, (asyncio.CancelledError, ThalovantTimeoutError, _TrustFileError)):
                raise
            raise self._connect_error(exc) from exc

    def _note_refusal(self, refused: bool, verdict: _Verdict | None = None) -> None:
        """Record how a session ended: refused, and whether its own key was.

        *verdict* is that of the session the reader saw end. The refusal is
        kept with it, so a wait on that session raises it even when a redial
        or a disconnect has moved the transport on by the time the wait
        resumes, and a later session's refusal never replaces it.
        """
        from . import _noise

        self.closed_refused = refused
        protocol = self._protocol
        self.closed_key_rejected = bool(refused and protocol is not None and protocol.pattern == _noise.PATTERN_XX)
        if refused and verdict is not None and not verdict.accepted:
            verdict.refusal = refusal_after_handshake(self, key_rejected=verdict.after_xx)

    def _begin_settling(self, carrier: Any) -> _Verdict:
        """Start the doubt a finished handshake leaves, or end it at once; returns the session's verdict.

        The handshake ends here when this side has written its last message.
        Whether the hub took it is known at once in two cases: after KK, whose
        answer the hub could only write with this client's pinned key and the
        password, and on a carrier whose every send the hub answers (HTTPS: a
        session it aborted is answered 401, the encrypted HELLO first). After
        XX on a socket the hub's verdict on the key and the password this
        side showed last is still to come, and comes only as a close: the
        session counts as accepted when the hub sends a frame under its keys
        (see ``_read``) or has kept the link for REFUSAL_SETTLE_MS.
        """
        from . import _noise

        protocol = self._protocol
        verdict = _Verdict(after_xx=protocol is not None and protocol.pattern == _noise.PATTERN_XX)
        self._verdict = verdict
        if getattr(carrier, "answers_each_send", False) or (
            protocol is not None and protocol.pattern == _noise.PATTERN_KK
        ):
            self._accept(verdict)
            return verdict
        self._settle_timer = asyncio.get_running_loop().call_later(
            REFUSAL_SETTLE_MS / 1000, self._window_closing, verdict, _READER_TURNS
        )
        return verdict

    def _window_closing(self, verdict: _Verdict, turns: int) -> None:
        """The refusal window has run out: believe the link once the reader has had its turns.

        "Still up" is only true after the reader has read what the socket
        held. On an event loop that was held up, this timer and a close the
        hub sent long before are handled in the same turn, the reader's task
        after both; accepting on the spot would call a refused link kept. So
        this runs again for ``_READER_TURNS`` turns of the loop and accepts
        on the last, unless the reader, or the socket itself, has seen the
        link end by then.
        """
        self._settle_timer = None
        carrier = self._carrier
        if verdict is not self._verdict or not self._transport_connected or carrier is None or not carrier.open_ok():
            return
        if turns <= 0:
            self._accept(verdict)
            return
        self._settle_timer = asyncio.get_running_loop().call_soon(self._window_closing, verdict, turns - 1)

    def _accept(self, verdict: _Verdict) -> None:
        """The hub is known to hold the session *verdict* belongs to."""
        if verdict.settled.is_set():
            return
        verdict.accepted = True
        verdict.settled.set()
        if verdict is self._verdict:
            self.accepted.set()

    def _end_session(self) -> None:
        """The session last opened is over: wake whoever waits on its verdict."""
        verdict = self._verdict
        if verdict is not None:
            verdict.settled.set()

    def _stop_settling(self) -> None:
        """Cancel the refusal window's timer; the session it was for is over or replaced."""
        timer, self._settle_timer = self._settle_timer, None
        if timer is not None:
            timer.cancel()

    def verdict(self) -> _Verdict | None:
        """The verdict of the session last opened, for a caller to hold across a write."""
        return self._verdict

    async def settle(self, verdict: _Verdict | None = None) -> None:
        """Return once the hub is known to hold the session; raise if it ended first.

        ``connect()`` returns when this side has finished the handshake, which
        after XX is before the hub has judged it. This waits for the hub's
        side: at once when the session is already accepted (see
        ``_begin_settling``), else until the hub sends a frame under the
        session's keys or the refusal window (REFUSAL_SETTLE_MS from the end
        of the handshake) passes with the link up. A session that ends first
        raises: :class:`ThalovantClientKeyRejectedError` or
        :class:`ThalovantHubRefusedError` when the hub closed it the way it
        refuses, :class:`ThalovantConnectionError` for any other end.

        *verdict* names the session: the one a send wrote on (see
        :meth:`verdict`). Without it, the session last opened.
        """
        if verdict is None:
            verdict = self._verdict
        if verdict is None:
            raise ThalovantConnectionError("The hub link is not up: no session for the hub to have confirmed.")
        if not verdict.settled.is_set():
            loop = asyncio.get_running_loop()
            if self.owner_loop is not loop:
                # The session's timer and reader run on the loop that opened
                # it; nothing settles it on this one.
                raise ThalovantConnectionError(
                    "The hub link was opened on another event loop; the hub's verdict on it cannot be awaited here."
                )
            limit = loop.time() + _VERDICT_WAIT_LIMIT_S
            waiter = asyncio.ensure_future(verdict.settled.wait())
            try:
                while not verdict.settled.is_set():
                    await asyncio.wait((waiter,), timeout=REFUSAL_SETTLE_MS / 1000)
                    # The window's timer settles the session, and so does
                    # whatever ends it, the reader last of all. This only
                    # keeps a session that has none of them from waiting for
                    # ever. One whose timer is still to run (the loop was
                    # held up) or whose reader is still at work (a socket
                    # answering a close with no status hands it over only
                    # when the hub ends the connection) is waited for again.
                    # Running out of time is never acceptance.
                    reader = self._reader
                    at_work = self._settle_timer is not None or (reader is not None and not reader.done())
                    if verdict is not self._verdict or not at_work or loop.time() >= limit:
                        break
            finally:
                waiter.cancel()
        if verdict.accepted:
            return
        if verdict.refusal is not None:
            raise copy.copy(verdict.refusal)
        raise ThalovantConnectionError(
            "The hub link closed right after the handshake, before the hub had confirmed the session."
        )

    def _check(self, generation: int) -> None:
        if generation != self._generation or not self._connecting:
            raise ThalovantConnectionError("Connection attempt was cancelled.")

    async def _handshake(self, carrier: Any, generation: int) -> None:
        protocol = self._protocol
        assert protocol is not None
        loop = asyncio.get_running_loop()
        if self.ca_file is not None:
            # Read again for each connection, so a replaced file is picked up.
            # It replaces the default authorities, so those are not loaded.
            self._ca_context = await loop.run_in_executor(None, _load_ca_file, self.ca_file)
            self._check(generation)
        elif self._external_session is None and not self.self_signed:
            # Loading the CA bundle reads files: do it once, off the loop.
            await loop.run_in_executor(None, _aiohttp.client_ssl)
        await carrier.open(self.connect_timeout)
        self._check(generation)
        self._mark_transport_open(socket=carrier.is_socket)
        deadline = loop.time() + self.handshake_timeout
        try:
            while not protocol.ready:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    raise ThalovantTimeoutError(self.handshake_timeout_message)
                try:
                    raw = await carrier.receive(remaining, handshake=True)
                except asyncio.TimeoutError:
                    raise ThalovantTimeoutError(self.handshake_timeout_message) from None
                except _Closed as closed:
                    if closed.refused:
                        raise ThalovantHubRefusedError(
                            "The hub refused this connection's credentials."
                        ) from None
                    raise ThalovantConnectionError(
                        f"HiveMind {self.carrier_name} closed before handshake completed ({closed.code})."
                    ) from None
                self._check(generation)
                if raw is None:
                    continue
                # The negotiation reads and writes the identity store -- the pin,
                # the static key, the PSK cache -- so it runs off the loop; an
                # application's loop never waits on a disk.
                step = await loop.run_in_executor(None, protocol.receive, raw)
                self._check(generation)
                if step.need_psk is not None:
                    # argon2id: about a tenth of a second of CPU, off the loop.
                    psk = await loop.run_in_executor(None, protocol.derive_psk)
                    self._check(generation)
                    step = await loop.run_in_executor(None, protocol.provide_psk, psk)
                for frame in step.send:
                    await carrier.send(frame, self.send_timeout)
                self._check(generation)
                for message in step.messages:
                    self._deliver(message)
        except ThalovantHubRefusedError as refusal:
            if protocol.ready and not isinstance(refusal, ThalovantClientKeyRejectedError):
                # Refused while the last frames of a handshake this client had
                # completed were going out -- an HTTPS hub answers the
                # encrypted HELLO with 401 once it has aborted on the key XX
                # just showed it. The same verdict as a close right after.
                self._note_refusal(True)
                raise refusal_after_handshake(self) from None
            # Any refusal in the middle of the exchange -- a WebSocket closed
            # with a refusal code, an HTTP request answered 401 or 403 -- is a
            # verdict on a KK first message too: the next attempt uses XX.
            protocol.refused_during_handshake()
            raise

    async def _read(self, carrier: Any, generation: int, verdict: _Verdict) -> None:
        protocol = self._protocol
        assert protocol is not None
        error: BaseException | None = None
        # Whether the hub has sent anything that decrypted under this
        # session's keys: once it has, it accepted the credentials, and no
        # close after that is a refusal.
        authenticated = False
        try:
            while generation == self._generation:
                try:
                    raw = await carrier.receive(None, handshake=False)
                except _Closed as closed:
                    self._note_refusal(closed.refused and not authenticated, verdict)
                    error = ThalovantConnectionError(
                        f"HiveMind {self.carrier_name} connection closed ({closed.code})."
                    )
                    break
                if raw is None:
                    continue
                step = protocol.receive(raw)
                authenticated = True
                self._accept(verdict)
                for message in step.messages:
                    self._deliver(message)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the read loop ends on anything, and reports it
            error = exc
            # An HTTPS poll answered 401 or 403: the hub's listener refusing
            # the session, as a WebSocket close with a refusal code does.
            self._note_refusal(isinstance(exc, ThalovantHubRefusedError) and not authenticated, verdict)
        finally:
            # However the reader ends, its session is over: with the refusal
            # just noted, if it read one.
            verdict.settled.set()
            if generation == self._generation and self._transport_connected:
                self._transport_connected = False
                if error is not None:
                    self._fail_connection(error)
                else:
                    self._mark_closed()
                self.stopped.set()
                with contextlib.suppress(Exception):
                    await carrier.close_socket()
                await self._close_owned_session()

    async def _abort_connection(self, carrier: Any, generation: int, error: BaseException) -> None:
        if generation == self._generation:
            self._carrier = None
            self._connecting = False
            self._transport_connected = False
            if not isinstance(error, asyncio.CancelledError):
                self._fail_connection(error)
            self._end_session()
            self.stopped.set()
        if carrier is not None:
            # Keep the primary failure; a failed cleanup stays retained for an
            # explicit retry through disconnect().
            with contextlib.suppress(BaseException):
                await self._close_carrier_once(carrier)
        if generation == self._generation:
            await self.release_session()

    async def _close_carrier_once(self, carrier: Any, *, retry_failed: bool = False) -> None:
        """Close *carrier* once; a concurrent caller waits for the same close.

        A failed close is retained with its carrier -- an HTTP admission the
        hub still holds -- and only an explicit ``disconnect()`` retries it.
        """
        task: asyncio.Future[None] | None = carrier.cleanup_task
        if task is not None:
            if not task.done():
                await asyncio.shield(task)
                return
            if carrier.cleanup_error is None:
                return
            if not retry_failed:
                raise carrier.cleanup_error
        task = asyncio.ensure_future(self._run_cleanup(carrier))
        task.add_done_callback(_consume)
        carrier.cleanup_task = task
        await asyncio.shield(task)

    async def _run_cleanup(self, carrier: Any) -> None:
        try:
            await carrier.close()
        except BaseException as error:
            carrier.cleanup_error = error
            self._failed_cleanup = (carrier, error)
            self._transport_connected = False
            self._fail_connection(error)
            raise
        carrier.cleanup_error = None
        if self._failed_cleanup is not None and self._failed_cleanup[0] is carrier:
            self._failed_cleanup = None

    async def disconnect(self) -> None:
        self._own()
        await self._disconnect(retry_failed=True)

    async def _retire_connection(self) -> None:
        """Automatic cancellation never silently retries a failed admission."""
        self._own()
        await self._disconnect(retry_failed=False)

    def _stop_attempt(self) -> None:
        attempt = self._attempt_task
        if attempt is not None and not attempt.done() and attempt is not asyncio.current_task():
            self._attempt_stopped = attempt
            attempt.cancel()

    async def _disconnect(self, *, retry_failed: bool) -> None:
        self._stop_attempt()
        self._stop_settling()
        # Before the cleanup, which can take its time: whoever waits on the
        # session is told now that it is over.
        self._end_session()
        if self._closing:
            # An existing cleanup owns the old connection; invalidate an
            # attempt waiting on it without running it twice.
            self._generation += 1
            self._connecting = False
            if retry_failed:
                raise ThalovantConnectionError("Connection cleanup is already in progress.")
            return
        carrier = self._failed_cleanup[0] if self._failed_cleanup is not None else self._carrier
        self._carrier = None
        self._generation += 1
        self._connecting = False
        self._transport_connected = False
        self._closing = carrier is not None
        reader, self._reader = self._reader, None
        try:
            if reader is not None and not reader.done() and reader is not asyncio.current_task():
                reader.cancel()
                with contextlib.suppress(BaseException):
                    await reader
            if carrier is not None:
                await self._close_carrier_once(carrier, retry_failed=retry_failed)
            self._mark_closed()
        finally:
            self._closing = False
            self.stopped.set()
            await self.release_session()

    # -- sending --------------------------------------------------------------------

    def _require_live(self) -> tuple[Any, NoiseClientProtocol]:
        carrier, protocol = self._carrier, self._protocol
        if carrier is None or protocol is None or not self.is_connected():
            error = self.last_error()
            detail = f": {redact_error_text(error)}" if error else ""
            raise _NotSentError(
                f"HiveMind {self.carrier_name} transport is not connected{detail}"
            )
        return carrier, protocol

    async def _send(self, message: dict[str, Any]) -> Any:
        carrier, protocol = self._require_live()
        if self._send_lock is None:
            self._send_lock = asyncio.Lock()
        lock = self._send_lock
        # Waiting for the lock can be cancelled: a message still queued behind
        # another is withdrawn whole, and the link is untouched. Once it holds
        # the lock the write is shielded: a caller cancelled half-way must not
        # leave half a chunked message on the wire, or the next sender's frames
        # out of nonce order.
        gate = SEND_GATE.get()
        if gate is None:
            await lock.acquire()
        else:
            await gate.acquire(lock)
        write = asyncio.ensure_future(self._write(carrier, protocol, message, lock, gate))
        write.add_done_callback(_consume)
        return await asyncio.shield(write)

    async def _write(
        self,
        carrier: Any,
        protocol: NoiseClientProtocol,
        message: dict[str, Any],
        lock: asyncio.Lock,
        gate: SendGate | None = None,
    ) -> Any:
        try:
            if carrier is not self._carrier:
                raise _NotSentError(
                    f"HiveMind {self.carrier_name} transport is not connected"
                )
            if gate is not None:
                # Before the message is sealed: a sealed frame that is not
                # sent would leave a hole in the session's nonces.
                gate.admit()
            try:
                result = None
                for index, frame in enumerate(protocol.seal(message)):
                    try:
                        result = await carrier.send(frame, self.send_timeout)
                    except _NotSentError as error:
                        if index == 0:
                            raise
                        # Part of the message is out: no longer "not sent".
                        raise ThalovantConnectionError(str(error)) from None
                return result
            except (ThalovantConnectionError, ThalovantTimeoutError) as error:
                self._fail_live(carrier, error)
                raise
            except Exception as error:
                self._fail_live(carrier, error)
                raise ThalovantConnectionError(
                    f"Could not send the HiveMind {self.carrier_name} message."
                ) from error
        finally:
            lock.release()

    def _fail_live(self, carrier: Any, error: BaseException) -> None:
        if carrier is self._carrier:
            self._transport_connected = False
            self._fail_connection(error)
            reader = self._reader
            if reader is None or reader.done():
                self._end_session()
            # Else the reader ends the session, once the socket closed below
            # lets it go: it may hold the hub's close, and with it the reason
            # this write failed.
            self.stopped.set()
            spawn(carrier.close_socket(), None)

    def _bus_frame(self, event_type: str, data: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        return {
            "msg_type": "bus",
            "payload": {
                "type": event_type,
                "data": data,
                "context": _runtime_bus_context(
                    context,
                    useragent=self.useragent,
                    session_id=self.session_id,
                    site_id=self.identity.site_id,
                ),
            },
            "metadata": {},
            "route": [],
            "node": None,
            "target_site_id": None,
            "target_pubkey": None,
            "source_peer": None,
        }

    async def emit_event(self, event_type: str, data: dict[str, Any], context: dict[str, Any]) -> Any:
        return await self._send(self._bus_frame(event_type, data, context))

    async def send_hive_message(self, message: dict[str, Any], *, encrypt: bool = True) -> Any:
        # The flag stays for source compatibility; v3 application traffic is
        # always encrypted and cannot bypass the authenticated channel.
        return await self._send(dict(message))

    async def send_hive_frame(
        self, kind: str, event_type: str, data: dict[str, Any], context: dict[str, Any]
    ) -> Any:
        # Nested, because that is what a hub reads: it takes ``payload`` of a
        # mesh frame as a HiveMessage of its own, re-stamps the route on it and
        # forwards *that*. A flat frame would lose the route.
        inner = self._bus_frame(event_type, data, context)
        return await self._send(
            {
                "msg_type": kind,
                "payload": inner,
                "metadata": {},
                "route": [],
                "node": None,
                "target_site_id": None,
                "target_pubkey": None,
                "source_peer": None,
            }
        )


#: A verified-origin claim only this node may make; see :func:`receive_bus`.
VERIFIED_SOURCE_PEER_KEY = "hivemind_verified_source_peer"


def receive_bus(message: BusMessage) -> BusMessage:
    """Take a bus message from the hub in, as a HiveMind node does (HIVEMIND-BRIDGE-1 §3.1).

    - A claim that the message was verified as coming from some peer is
      dropped: nothing on this path verifies a signature, so a sender could
      otherwise set it and have it believed.
    - ``destination`` becomes ``source``: from here on the message is this
      node's own, as a satellite's local bus sees it.

    The context as it arrived is kept in ``wire_context``, which is what a
    reply is routed from.
    """
    context = message.context
    if message.wire_context is None:
        message.wire_context = copy.deepcopy(context)
    context.pop(VERIFIED_SOURCE_PEER_KEY, None)
    if "destination" in context:
        context["source"] = context.pop("destination")
    return message


def _consume(future: asyncio.Future[Any]) -> None:
    """Retrieve an outcome nobody awaits any more."""
    if not future.cancelled():
        future.exception()


# -- WebSocket ---------------------------------------------------------------------------


class _WSSCarrier:
    is_socket = True
    #: A frame written to the socket gets no answer of its own.
    answers_each_send = False

    def __init__(self, transport: AsyncHiveMindWSSTransport) -> None:
        self._transport = transport
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self.cleanup_task: asyncio.Future[None] | None = None
        self.cleanup_error: BaseException | None = None

    def open_ok(self) -> bool:
        return self._ws is not None and not self._ws.closed

    def alive(self) -> bool:
        return self.open_ok()

    def start(self) -> None:
        """Nothing to start: the socket delivers frames as they come."""

    async def open(self, timeout: float) -> None:
        transport = self._transport
        url = transport._authorized_wss_url()
        options: dict[str, Any] = {}
        if transport._external_session is None:
            # A proxy named in the environment, as websocket-client honoured
            # one; never for a ws:// link to this computer.
            options["proxy"] = _aiohttp.proxy_for(url)
        try:
            connecting: Any = self._dial(
                url,
                **options,
                heartbeat=transport.heartbeat,
                autoping=True,
                max_msg_size=_MAX_FRAME,
                ssl=transport._ssl(),
                timeout=_aio().ClientWSTimeout(ws_close=min(10.0, transport.send_timeout)),
                headers={"User-Agent": transport.useragent},
            )
            self._ws = await asyncio.wait_for(connecting, timeout)
        except asyncio.TimeoutError:
            raise ThalovantConnectionError("Could not reach the hub (timed out opening the socket).") from None
        except _aio().WSServerHandshakeError as err:
            # Never chain the cause: its text carries the URL, and the URL
            # carries the access key.
            if err.status in (401, 403):
                raise ThalovantHubRefusedError(
                    f"The hub refused this connection's credentials (HTTP {err.status})."
                ) from None
            if 300 <= err.status < 400:
                # A session of the caller's, where the request itself refuses
                # the redirect; a session of the SDK's raises from its trace.
                raise _RedirectedError(_REDIRECT_REFUSED) from None
            raise ThalovantConnectionError(
                f"The hub refused the WebSocket upgrade (HTTP {err.status})."
            ) from None
        except (_aio().ClientError, OSError) as err:
            raise ThalovantConnectionError(f"Could not reach the hub ({type(err).__name__}).") from None

    def _dial(self, url: str, **options: Any) -> Any:
        """The WebSocket being opened. Neither kind of session follows a redirect."""
        transport = self._transport
        session = transport._http_session()
        if transport._external_session is None:
            # The SDK's own: its trace refuses a redirect.
            return session.ws_connect(url, **options)
        return _open_websocket(session, url, **options)

    async def receive(self, timeout: float | None, *, handshake: bool) -> str | bytes | None:
        ws = self._ws
        if ws is None:
            raise _Closed(None, refused=False)
        if timeout is None:
            message = await ws.receive()
        else:
            message = await asyncio.wait_for(ws.receive(), timeout)
        if message.type is _aio().WSMsgType.TEXT:
            return str(message.data)
        if message.type is _aio().WSMsgType.BINARY:
            return bytes(message.data)
        code = message.data if message.type is _aio().WSMsgType.CLOSE else ws.close_code
        if message.type is _aio().WSMsgType.ERROR:
            code = None
        if code == 0:
            code = _NO_STATUS  # aiohttp's reading of a close frame with no status
        raise _Closed(code, refused=close_refuses(code))

    async def send(self, frame: str | bytes, timeout: float) -> None:
        ws = self._ws
        if ws is None or ws.closed:
            raise _NotSentError("HiveMind WSS transport is not connected.")
        try:
            if isinstance(frame, str):
                await asyncio.wait_for(ws.send_str(frame), timeout)
            else:
                await asyncio.wait_for(ws.send_bytes(frame), timeout)
        except asyncio.TimeoutError:
            raise ThalovantTimeoutError("HiveMind WSS send timed out.") from None
        except (_aio().ClientError, OSError, RuntimeError) as err:
            raise ThalovantConnectionError(f"HiveMind WSS send failed: {type(err).__name__}") from None

    async def close_socket(self) -> None:
        ws = self._ws
        if ws is not None and not ws.closed:
            await ws.close()

    async def close(self) -> None:
        await self.close_socket()


class AsyncHiveMindWSSTransport(AsyncHiveMindTransport):
    """HiveMind v3 over a WebSocket, on ``aiohttp``."""

    carrier_name = "WSS"

    def __init__(self, identity: ThalovantIdentity, **kwargs: Any) -> None:
        self.heartbeat = float(kwargs.pop("heartbeat", WSS_HEARTBEAT_SECONDS))
        super().__init__(identity, **kwargs)

    def _endpoint(self) -> Any:
        """The WebSocket endpoint, parsed, or an error when it may not be dialled.

        Every use of the endpoint goes through here -- the preflight, the pin
        and the URL that carries the access key -- so a ``ws://`` link that
        :func:`thalovant._cleartext.check_cleartext` refuses is never built.
        """
        endpoint = self.identity.endpoint_for("wss")
        if not endpoint:
            raise ThalovantConnectionError("The identity does not include a WSS endpoint.")
        parsed = urlparse(endpoint)
        if parsed.scheme not in {"ws", "wss"} or not parsed.netloc:
            raise ThalovantConnectionError("WSS endpoint must start with ws:// or wss://.")
        if parsed.scheme == "ws":
            check_cleartext("ws", parsed.hostname, allow_cleartext=self.allow_cleartext)
        return parsed

    def _tls_host(self) -> str | None:
        """The hub's host over ``wss://``; ``None`` over ``ws://``, which has no certificate."""
        parsed = self._endpoint()
        # The host alone: the rest of the authority can hold a user and a password.
        return (parsed.hostname or "the hub") if parsed.scheme == "wss" else None

    def _pin_id(self) -> str:
        # hivemind-bus-client pinned the hub's key under "<scheme>://<host>:<port>";
        # a device that upgrades keeps the pin it already has.
        parsed = self._endpoint()
        host = parsed.hostname or parsed.netloc
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port = parsed.port or (443 if parsed.scheme == "wss" else 80)
        return f"{parsed.scheme}://{host}:{port}"

    def _preflight(self) -> None:
        self._endpoint()

    def _authorized_wss_url(self, *, key: str | None = None, useragent: str | None = None) -> str:
        parsed = self._endpoint()
        key = self.identity.access_key if key is None else key
        useragent = self.useragent if useragent is None else useragent
        authorization = base64.b64encode(f"{useragent}:{key}".encode("utf-8")).decode("ascii")
        query = [
            item
            for item in parse_qsl(parsed.query, keep_blank_values=True)
            if item[0] != "authorization"
        ]
        query.append(("authorization", authorization))
        return str(urlunparse((parsed.scheme, parsed.netloc, parsed.path or "", "", urlencode(query), "")))

    def _new_carrier(self) -> _WSSCarrier:
        self._endpoint()
        return _WSSCarrier(self)

    def _connect_error(self, error: BaseException) -> BaseException:
        if isinstance(error, ThalovantClientKeyRejectedError):
            return _key_rejected_again(error)
        if isinstance(error, ThalovantHubRefusedError):
            return ThalovantHubRefusedError("HiveMind WSS connect failed: the hub refused the credentials.")
        if isinstance(error, ThalovantHubKeyChangedError):
            return ThalovantHubKeyChangedError("HiveMind WSS connect failed: the hub's Noise key is not the one pinned.")
        if isinstance(error, (_RedirectedError, _RedirectsNotRefusedError)):
            return ThalovantConnectionError(f"HiveMind WSS connect failed: {error}")
        return ThalovantConnectionError("HiveMind WSS connect failed.")


# -- HTTPS polling ------------------------------------------------------------------------


class _HTTPCarrier:
    """Cookie-affine HTTPS carrier: admission, polling, sends, and cleanup."""

    is_socket = False
    #: Every send is a request the hub answers: 401 for a session it aborted.
    answers_each_send = True

    def __init__(self, transport: AsyncHiveMindHTTPTransport) -> None:
        self._transport = transport
        self.base_url = transport.identity.endpoint_base()
        self._auth = base64.b64encode(
            f"{transport.useragent}:{transport.identity.access_key}".encode()
        ).decode("ascii")
        self._admitted = False
        self._connected = False
        self._queue: asyncio.Queue[str | bytes | None] = asyncio.Queue()
        self._poller: asyncio.Task[None] | None = None
        self._deadline: float | None = None
        self._closed = False
        self._stopped = False
        self._request_lock = asyncio.Lock()
        self._admission: asyncio.Future[dict[str, Any]] | None = None
        self.cleanup_task: asyncio.Future[None] | None = None
        self.cleanup_error: BaseException | None = None

    def open_ok(self) -> bool:
        return self._connected and not self._stopped

    def alive(self) -> bool:
        return bool(self.open_ok() and (self._poller is None or not self._poller.done()))

    def start(self) -> None:
        """Begin polling for what the hub has queued for this session."""
        if self._poller is None:
            self._deadline = None
            self._poller = asyncio.ensure_future(self._poll_forever())

    async def request(self, path: str, *, method: str = "GET", data: dict[str, str] | None = None) -> dict[str, Any]:
        transport = self._transport
        loop = asyncio.get_running_loop()
        async with self._request_lock:
            remaining = transport.send_timeout
            if self._deadline is not None:
                remaining = min(remaining, self._deadline - loop.time())
            if remaining <= 0:
                raise ThalovantTimeoutError("HiveMind HTTP Noise handshake timed out.")
            headers = {"User-Agent": transport.useragent}
            if transport._replica_cookie:
                headers["Cookie"] = transport._replica_cookie
            options: dict[str, Any] = {}
            if transport._external_session is None:
                options["proxy"] = _aiohttp.proxy_for(self.base_url)
            try:
                async with transport._http_session().request(
                    method,
                    f"{self.base_url}{path}",
                    **options,
                    params={"authorization": self._auth},
                    data=data,
                    headers=headers,
                    ssl=transport._ssl(),
                    allow_redirects=False,
                    timeout=_aio().ClientTimeout(total=remaining),
                ) as response:
                    status = response.status
                    for value in response.headers.getall("Set-Cookie", []):
                        cookie = value.split(";", 1)[0].strip()
                        if cookie.startswith("hivemind_http_replica="):
                            transport._replica_cookie = cookie
                    text = await response.text()
            except asyncio.TimeoutError:
                detail = (
                    "HiveMind HTTP Noise handshake timed out."
                    if self._deadline is not None
                    else "HiveMind HTTP request timed out."
                )
                raise ThalovantTimeoutError(detail) from None
            except (_aio().ClientError, OSError):
                raise ThalovantConnectionError("HiveMind HTTP request failed.") from None
        if 300 <= status < 400:
            raise ThalovantConnectionError("HiveMind HTTP endpoint redirected the request.")
        if not 200 <= status < 300:
            if status in (401, 403):
                # The hub's HTTP listener turning the credentials away, as a
                # WebSocket upgrade answered 401 or 403 does.
                raise ThalovantHubRefusedError(f"HiveMind HTTP request was refused with HTTP {status}.")
            raise ThalovantConnectionError(f"HiveMind HTTP request failed with HTTP {status}.")
        try:
            body = json.loads(text)
        except ValueError:
            raise ThalovantConnectionError("Invalid HiveMind HTTP response.") from None
        if not isinstance(body, dict):
            raise ThalovantConnectionError("Invalid HiveMind HTTP response.")
        # The upstream /disconnect handler answers this exactly when an
        # earlier successful acknowledgment was lost.
        already = path == "/disconnect" and body == {"error": "Already Disconnected"}
        if body.get("error") and not already:
            raise ThalovantConnectionError("HiveMind HTTP request was refused.")
        return body

    async def _admit(self) -> dict[str, Any]:
        body = await self.request("/connect", method="POST")
        self._admitted = True
        return body

    async def open(self, timeout: float) -> None:
        transport = self._transport
        loop = asyncio.get_running_loop()
        self._deadline = loop.time() + transport.connect_timeout + transport.handshake_timeout
        # Shielded: once the hub may have admitted this client, the answer is
        # read whatever happens to the caller, so cleanup knows there is an
        # admission to release rather than leaving one on the hub.
        self._admission = asyncio.ensure_future(self._admit())
        self._admission.add_done_callback(_consume)
        body = await asyncio.shield(self._admission)
        if body.get("status") not in (None, "Connected"):
            raise ThalovantConnectionError("Invalid HiveMind HTTP admission response.")
        self._connected = True

    async def _poll(self) -> None:
        messages = (await self.request("/get_messages")).get("messages")
        if not isinstance(messages, list):
            raise ThalovantConnectionError("Invalid HiveMind HTTP message response.")
        for raw in messages:
            if not isinstance(raw, str):
                raise ThalovantConnectionError("Invalid HiveMind HTTP cleartext frame.")
            self._queue.put_nowait(raw)
        protocol = self._transport._protocol
        if protocol is not None and protocol.session is not None:
            frames = (await self.request("/get_binary_messages")).get("b64_messages")
            if not isinstance(frames, list):
                raise ThalovantConnectionError("Invalid HiveMind HTTP binary response.")
            for raw in frames:
                if not isinstance(raw, str):
                    raise ThalovantConnectionError("Invalid HiveMind HTTP binary frame.")
                try:
                    self._queue.put_nowait(base64.b64decode(raw, validate=True))
                except ValueError:
                    raise ThalovantConnectionError("Invalid HiveMind HTTP binary frame.") from None

    async def _poll_forever(self) -> None:
        interval = self._transport.handshake_poll_interval
        try:
            while not self._stopped:
                await asyncio.sleep(interval)
                await self._poll()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - a failed poll ends the session, whatever failed
            self._stopped = True
            self._queue.put_nowait(None)
            self._transport._poll_error = exc

    async def receive(self, timeout: float | None, *, handshake: bool) -> str | bytes | None:
        if handshake:
            if self._queue.empty():
                await self._poll()
            if self._queue.empty():
                await asyncio.sleep(min(self._transport.handshake_poll_interval, max(timeout or 0, 0)))
                return None
            return self._queue.get_nowait()
        raw = await self._queue.get()
        if raw is None:
            error = getattr(self._transport, "_poll_error", None)
            if error is not None:
                raise error
            raise _Closed(None, refused=False)
        return raw

    async def send(self, frame: str | bytes, timeout: float) -> Any:
        data = (
            {"message": frame}
            if isinstance(frame, str)
            else {"message": base64.b64encode(frame).decode("ascii"), "binary": "1"}
        )
        return await self.request("/send_message", method="POST", data=data)

    async def close_socket(self) -> None:
        self._stopped = True
        poller = self._poller
        if poller is not None and not poller.done() and poller is not asyncio.current_task():
            poller.cancel()
            with contextlib.suppress(BaseException):
                await poller
        self._connected = False
        self._queue.put_nowait(None)

    async def close(self) -> None:
        await self.close_socket()
        admission = self._admission
        if admission is not None and not admission.done():
            # Wait for the admission it may have been given, then release it.
            await asyncio.wait({admission})
        if self._admitted:
            loop = asyncio.get_running_loop()
            try:
                self._deadline = loop.time() + min(2.0, self._transport.send_timeout)
                reply = await self.request("/disconnect", method="POST")
                if reply != {"error": "Already Disconnected"} and (
                    reply.get("status") != "Disconnected" or reply.get("ok") is False
                ):
                    raise ThalovantConnectionError("Invalid disconnect acknowledgment.")
            except Exception:  # noqa: BLE001 - retained for an explicit retry, whatever failed
                # Keep this admission and its replica cookie for an explicit
                # retry. Never log what the server or the error said.
                raise ThalovantConnectionError(
                    "HiveMind HTTP disconnect was not acknowledged; admission is retained."
                ) from None
            finally:
                self._deadline = None
            self._admitted = False
        self._closed = True


class AsyncHiveMindHTTPTransport(AsyncHiveMindTransport):
    """HiveMind v3 over HTTPS polling, on ``aiohttp``."""

    carrier_name = "HTTP"
    handshake_timeout_message = "HiveMind HTTP Noise handshake timed out."

    def __init__(self, identity: ThalovantIdentity, **kwargs: Any) -> None:
        self.handshake_poll_interval = float(kwargs.pop("handshake_poll_interval", 0.1))
        self.handshake_settle_seconds = float(kwargs.pop("handshake_settle_seconds", 0.1))
        kwargs.pop("compress", None)
        kwargs.pop("binarize", None)
        super().__init__(identity, **kwargs)
        #: The replica that admitted this client. Kept across reconnects: a
        #: new session must return to the replica whose admission it owns.
        self._replica_cookie = ""
        self._poll_error: BaseException | None = None

    def _pin_id(self) -> str:
        return self.identity.endpoint_base()

    def _tls_host(self) -> str | None:
        """The hub's host: this carrier is always HTTPS."""
        return urlparse(self.identity.endpoint_base()).hostname or "the hub"

    def _preflight(self) -> None:
        scheme = urlparse(self.identity.endpoint_base()).scheme
        if scheme != "https":
            raise ThalovantConnectionError(
                f"Refusing to use the HTTP transport over {scheme or 'no'}://. "
                "It needs an https:// endpoint: without TLS every message and the "
                "access key travel in the clear."
            )

    def _new_carrier(self) -> _HTTPCarrier:
        self._preflight()
        self._poll_error = None
        return _HTTPCarrier(self)

    def _raise_for_emit_response(self, response: Any) -> None:
        try:
            raise_for_emit_response(response)
        except ThalovantConnectionError as error:
            self._last_error = error
            raise

    def _connect_error(self, error: BaseException) -> BaseException:
        if isinstance(error, ThalovantClientKeyRejectedError):
            return _key_rejected_again(error)
        if isinstance(error, ThalovantHubRefusedError):
            return ThalovantHubRefusedError(
                "Could not establish the HiveMind HTTP Noise session: the hub refused the credentials."
            )
        if isinstance(error, ThalovantHubKeyChangedError):
            return ThalovantHubKeyChangedError(
                "Could not establish the HiveMind HTTP Noise session: the hub's Noise key is not the one pinned."
            )
        return ThalovantConnectionError("Could not establish the HiveMind HTTP Noise session.")


def raise_for_emit_response(response: Any) -> None:
    """Map an HTTP send response onto the SDK's errors (kept for callers)."""
    status_code = getattr(response, "status_code", None)
    try:
        body = response.json()
    except Exception:  # noqa: BLE001 - a body that is not JSON is no body
        body = {}
    error = body.get("error") if isinstance(body, dict) else None
    if error:
        redacted = redact_error_text(error)
        if "not connected" in str(error).lower():
            raise ThalovantConnectionError(f"HiveMind HTTP send failed: {redacted}")
        raise ThalovantRuntimeError(f"HiveMind HTTP send failed: {redacted}")
    if getattr(response, "ok", False) is False:
        detail = redact_error_text(getattr(response, "text", "")) or f"HTTP {status_code or 'error'}"
        raise ThalovantRuntimeError(f"HiveMind HTTP send failed: {detail}")
