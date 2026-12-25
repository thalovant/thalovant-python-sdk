"""A send that waits for no answer does not succeed on a link the hub refused.

Found live: ``thalovant emit`` printed ``sent`` and exited 0 while the hub's
log said it had refused the connection. The identity file was a copy without
its key folder, so the SDK made a new Noise key; the hub had pinned another
one for that connection, aborted when the XX handshake showed it, and closed.
The client had finished its side of the handshake by then, so ``connect()``
had returned, the event was already on the wire, and the close reached a
client that was no longer looking.

The hub here is ``fake_hub.FakeHub`` with the one thing a loopback socket does
not have, distance: it reads the frames already on their way (the encrypted
HELLO and the event) before its close arrives. hivemind-core 5.3 closes with
1008; older ones with no status. Both are covered.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

import pytest

import thalovant.cli as cli
from carrier_hub import HttpsHub
from fake_hub import FakeHub, HubThread
from test_client import FakeTransport
from test_client import identity as client_identity
from thalovant import (
    AsyncThalovantClient,
    ThalovantClient,
    ThalovantClientKeyRejectedError,
    ThalovantConnectionError,
    ThalovantHealth,
    ThalovantHubRefusedError,
    _hive,
)

UTTERANCE = "appelle Zoé Bérubé"

Send = Callable[[AsyncThalovantClient], Awaitable[Any]]

#: Every call that writes a frame and waits for nothing.
SENDS: dict[str, Send] = {
    "emit": lambda client: client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}),
    "emit an utterance": lambda client: client.emit("recognizer_loop:utterance", {"utterances": [UTTERANCE]}),
    "send_utterance": lambda client: client.send_utterance(UTTERANCE, lang="fr-ca"),
    "send_action": lambda client: client.send_action("oui", title="Oui"),
    "send_code": lambda client: client.send_code("4521"),
    "reply": lambda client: client.reply({"type": "skill.question", "context": {}}, "skill.answer", {"ok": True}),
    "propagate": lambda client: client.propagate("mesh.note", {"from": UTTERANCE}),
    "escalate": lambda client: client.escalate("mesh.note", {"from": UTTERANCE}),
    "broadcast": lambda client: client.broadcast("mesh.note", {"from": UTTERANCE}),
}


@pytest.fixture(autouse=True)
def config_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """No test here looks for a key outside its own folder."""
    home = tmp_path / "xdg"
    home.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    return home


async def _hub_that_pinned_another_key(tmp_path: Path, *, code: int | None, reads: int) -> tuple[FakeHub, Any]:
    """A hub one program has already paired with, about to meet a second key for the same identity."""
    hub = FakeHub()
    await hub.start()
    identity = hub.identity(hub.register())
    satellite = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "satellite"), auto_reconnect=False)
    await satellite.connect(timeout=10)
    await satellite.close()
    hub.key_refusal_code = code
    hub.key_refusal_reads = reads
    return hub, identity


def _transport(client: AsyncThalovantClient) -> Any:
    return client._link.transport


# -- the client -----------------------------------------------------------------------


@pytest.mark.parametrize("code", [1008, None], ids=["closed with 1008", "closed with no status"])
@pytest.mark.parametrize("send", SENDS.values(), ids=SENDS.keys())
def test_a_send_the_hub_refused_raises_the_refusal(tmp_path: Path, send: Send, code: int | None) -> None:
    """The close lands after the frame is written: that used to return as if sent."""

    async def exercise() -> tuple[BaseException, FakeHub]:
        hub, identity = await _hub_that_pinned_another_key(tmp_path, code=code, reads=2)
        client = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"))
        try:
            with pytest.raises(ThalovantConnectionError) as caught:
                await asyncio.wait_for(send(client), 20)
            return caught.value, hub
        finally:
            await client.close()
            await hub.stop()

    error, hub = asyncio.run(exercise())
    assert isinstance(error, ThalovantClientKeyRejectedError), repr(error)
    assert error.key_folder == str(tmp_path / "tool")
    assert "Re-pair, or share the key folder" in str(error)
    # The hub read the HELLO and the frame, and neither reached its bus.
    assert hub.dropped_after_refusal == 2
    assert hub.sessions == []
    # Paired once, refused once: the frame is not written a second time.
    assert hub.attempts == 2


@pytest.mark.parametrize("send", [SENDS["emit"], SENDS["send_utterance"]], ids=["emit", "send_utterance"])
def test_a_close_that_lands_before_the_write_is_the_same_refusal(tmp_path: Path, send: Send) -> None:
    """On a short path the close wins the race; that said "not connected", not why."""

    async def exercise() -> BaseException:
        hub, identity = await _hub_that_pinned_another_key(tmp_path, code=1008, reads=0)
        client = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"))
        try:
            with pytest.raises(ThalovantConnectionError) as caught:
                await asyncio.wait_for(send(client), 20)
            return caught.value
        finally:
            await client.close()
            await hub.stop()

    error = asyncio.run(exercise())
    assert isinstance(error, ThalovantClientKeyRejectedError), repr(error)
    assert "Re-pair, or share the key folder" in str(error)


def test_the_sync_client_raises_it_too(tmp_path: Path) -> None:
    running = HubThread()
    try:
        identity = running.hub.identity(running.hub.register())
        satellite = ThalovantClient(identity, noise_state_dir=str(tmp_path / "satellite"), auto_reconnect=False)
        satellite.connect(timeout=10)
        satellite.close()
        running.hub.key_refusal_code = 1008
        running.hub.key_refusal_reads = 2
        for send in (
            lambda client: client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}),
            lambda client: client.send_utterance(UTTERANCE, lang="fr-ca"),
        ):
            client = ThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"))
            try:
                with pytest.raises(ThalovantClientKeyRejectedError):
                    send(client)
            finally:
                client.close()
    finally:
        running.close()


def test_a_first_send_returns_once_the_refusal_window_has_passed(tmp_path: Path) -> None:
    """First contact is XX: the hub's verdict is a close or nothing, so the window is waited out."""

    async def exercise() -> tuple[float, dict[str, Any], bool]:
        hub = FakeHub()
        await hub.start()
        client = AsyncThalovantClient(hub.identity(hub.register()), noise_state_dir=str(tmp_path / "noise"))
        try:
            await client.connect(timeout=10)
            connected = time.monotonic()
            assert not _transport(client).accepted.is_set()
            await asyncio.wait_for(client.send_utterance(UTTERANCE, lang="fr-ca"), 20)
            waited = time.monotonic() - connected
            session = await asyncio.wait_for(hub.new_session.get(), 5)
            received = await asyncio.wait_for(session.received.get(), 5)
            return waited, received, _transport(client).accepted.is_set()
        finally:
            await client.close()
            await hub.stop()

    waited, received, accepted = asyncio.run(exercise())
    assert received["payload"]["type"] == "recognizer_loop:utterance"
    assert received["payload"]["data"]["utterances"] == [UTTERANCE]
    assert accepted
    # Not less than the window, less what the handshake's own bookkeeping took.
    assert waited >= _hive.REFUSAL_SETTLE_MS / 1000 - 0.1


def test_a_send_on_a_paired_link_has_nothing_to_wait_for(tmp_path: Path) -> None:
    """KK: the hub could only answer with this client's pinned key, so its answer is the verdict."""

    async def exercise() -> tuple[list[str], bool, bool, dict[str, Any]]:
        hub = FakeHub()
        await hub.start()
        identity = hub.identity(hub.register())
        state = str(tmp_path / "noise")
        first = AsyncThalovantClient(identity, noise_state_dir=state)
        await first.connect(timeout=10)
        await first.close()
        client = AsyncThalovantClient(identity, noise_state_dir=state)
        try:
            await client.connect(timeout=10)
            transport = _transport(client)
            accepted, timer = transport.accepted.is_set(), transport._settle_timer is not None
            await asyncio.wait_for(client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}), 20)
            await hub.new_session.get()  # the first client's
            session = await asyncio.wait_for(hub.new_session.get(), 5)
            return hub.patterns_chosen, accepted, timer, await asyncio.wait_for(session.received.get(), 5)
        finally:
            await client.close()
            await hub.stop()

    patterns, accepted, timer, received = asyncio.run(exercise())
    assert patterns == ["XXpsk2", "KKpsk0"]
    assert accepted and not timer
    assert received["payload"]["type"] == "ovos.utterance.handle"


def test_a_hub_that_has_spoken_has_accepted(tmp_path: Path) -> None:
    """A frame under the session's keys ends the doubt before the window does."""

    async def exercise() -> tuple[bool, bool]:
        hub = FakeHub()
        await hub.start()
        client = AsyncThalovantClient(hub.identity(hub.register()), noise_state_dir=str(tmp_path / "noise"))
        try:
            await client.connect(timeout=10)
            transport = _transport(client)
            before = transport.accepted.is_set()
            session = await asyncio.wait_for(hub.new_session.get(), 5)
            await session.send_bus("hub.says", {"word": "bonjour"})
            await asyncio.wait_for(transport.accepted.wait(), 5)
            pending = transport._settle_timer is not None  # the window had not passed
            await asyncio.wait_for(client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}), 20)
            return before, pending
        finally:
            await client.close()
            await hub.stop()

    before, pending = asyncio.run(exercise())
    assert not before and pending


def test_a_drop_inside_the_window_is_not_called_sent_nor_a_refusal(tmp_path: Path) -> None:
    """A hub in trouble (1011) says nothing about the credentials, and nothing about the frame."""

    async def exercise() -> BaseException:
        hub = FakeHub()
        await hub.start()

        async def fall_over(session: Any, _message: dict[str, Any]) -> None:
            await session.ws.close(code=1011)

        hub.responder = fall_over
        client = AsyncThalovantClient(
            hub.identity(hub.register()), noise_state_dir=str(tmp_path / "noise"), auto_reconnect=False
        )
        try:
            with pytest.raises(ThalovantConnectionError) as caught:
                await asyncio.wait_for(client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}), 20)
            return caught.value
        finally:
            await client.close()
            await hub.stop()

    error = asyncio.run(exercise())
    assert not isinstance(error, ThalovantHubRefusedError), repr(error)
    assert "before the hub had confirmed the session" in str(error)


def test_closing_the_client_ends_the_wait_without_an_error(tmp_path: Path) -> None:
    async def exercise() -> None:
        hub = FakeHub()
        await hub.start()
        client = AsyncThalovantClient(hub.identity(hub.register()), noise_state_dir=str(tmp_path / "noise"))
        try:
            await client.connect(timeout=10)
            sending = asyncio.ensure_future(client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}))
            session = await asyncio.wait_for(hub.new_session.get(), 5)
            await asyncio.wait_for(session.received.get(), 5)  # written, and now waiting out the window
            assert not sending.done()
            await client.close()
            await asyncio.wait_for(sending, 5)
        finally:
            await client.close()
            await hub.stop()

    asyncio.run(exercise())


def test_a_refusal_after_a_second_dial_is_still_raised(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A first dial that fails is cleaned up through ``close()``; that is not the caller hanging up."""

    async def exercise() -> int:
        hub, identity = await _hub_that_pinned_another_key(tmp_path, code=1008, reads=2)
        client = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"))
        dial = client.connect
        dials = 0

        async def first_dial_finds_nobody(*args: Any, **kwargs: Any) -> None:
            nonlocal dials
            dials += 1
            if dials == 1:
                raise ThalovantConnectionError("nobody answered the first dial")
            await dial(*args, **kwargs)

        monkeypatch.setattr(client, "connect", first_dial_finds_nobody)
        try:
            with pytest.raises(ThalovantClientKeyRejectedError):
                await asyncio.wait_for(client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}), 20)
            return dials
        finally:
            await client.close()
            await hub.stop()

    assert asyncio.run(exercise()) == 2


def test_a_window_that_runs_out_during_a_teardown_is_not_acceptance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disconnect cancels the window's timer before its close is done; time passing then proves nothing.

    Nor is it waited for: the wait ends when the teardown starts, however long the cleanup takes.
    """

    async def exercise() -> tuple[BaseException, float]:
        hub = FakeHub()
        await hub.start()
        client = AsyncThalovantClient(
            hub.identity(hub.register()), noise_state_dir=str(tmp_path / "noise"), auto_reconnect=False
        )
        try:
            await client.connect(timeout=10)
            transport = _transport(client)
            assert not transport.accepted.is_set()
            close_carrier = transport._close_carrier_once

            async def slow_close(carrier: Any, **kwargs: Any) -> None:
                await asyncio.sleep(_hive.REFUSAL_SETTLE_MS / 1000 + 0.3)
                await close_carrier(carrier, **kwargs)

            monkeypatch.setattr(transport, "_close_carrier_once", slow_close)
            waiting = asyncio.ensure_future(transport.settle())
            await asyncio.sleep(0)
            started = time.monotonic()
            teardown = asyncio.ensure_future(transport._disconnect(retry_failed=False))
            with pytest.raises(ThalovantConnectionError) as caught:
                await asyncio.wait_for(waiting, 10)
            waited = time.monotonic() - started
            await teardown
            return caught.value, waited
        finally:
            await client.close()
            await hub.stop()

    error, waited = asyncio.run(exercise())
    assert not isinstance(error, ThalovantHubRefusedError), repr(error)
    assert waited < _hive.REFUSAL_SETTLE_MS / 1000 / 2, waited


def test_a_held_up_event_loop_does_not_turn_a_refusal_into_sent(tmp_path: Path) -> None:
    """The program was busy past the window; the hub's close was on the socket all along."""
    running = HubThread()
    try:
        identity = running.hub.identity(running.hub.register())
        satellite = ThalovantClient(identity, noise_state_dir=str(tmp_path / "satellite"), auto_reconnect=False)
        satellite.connect(timeout=10)
        satellite.close()
        running.hub.key_refusal_code = 1008
        running.hub.key_refusal_reads = 1
        running.hub.key_refusal_delay = 0.3

        async def exercise() -> BaseException:
            client = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"), auto_reconnect=False)
            try:
                await client.connect(timeout=10)
                # Not a wait: the loop does not turn, so the window's timer and
                # the close are both overdue when it next does.
                time.sleep(_hive.REFUSAL_SETTLE_MS / 1000 + 0.25)  # noqa: ASYNC251
                assert not _transport(client).accepted.is_set()
                with pytest.raises(ThalovantConnectionError) as caught:
                    await asyncio.wait_for(client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}), 20)
                return caught.value
            finally:
                await client.close()

        error = asyncio.run(exercise())
    finally:
        running.close()
    assert isinstance(error, ThalovantClientKeyRejectedError), repr(error)


def test_a_loop_held_up_as_the_window_ends_does_not_pass_over_the_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window's timer has run, the program then holds the loop, and the hub's close arrives meanwhile."""
    running = HubThread()
    try:
        identity = running.hub.identity(running.hub.register())
        satellite = ThalovantClient(identity, noise_state_dir=str(tmp_path / "satellite"), auto_reconnect=False)
        satellite.connect(timeout=10)
        satellite.close()
        window = _hive.REFUSAL_SETTLE_MS / 1000
        running.hub.key_refusal_code = 1008
        running.hub.key_refusal_reads = 1
        running.hub.key_refusal_delay = window + 0.1
        window_closing = _hive.AsyncHiveMindTransport._window_closing
        held: list[float] = []

        def window_closing_then_busy(*args: Any, **kwargs: Any) -> None:
            window_closing(*args, **kwargs)
            if not held:
                held.append(0.4)
                time.sleep(held[0])  # the loop does not turn while the close comes in

        monkeypatch.setattr(_hive.AsyncHiveMindTransport, "_window_closing", window_closing_then_busy)

        async def exercise() -> BaseException:
            client = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"), auto_reconnect=False)
            try:
                with pytest.raises(ThalovantConnectionError) as caught:
                    await asyncio.wait_for(client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}), 20)
                return caught.value
            finally:
                await client.close()

        error = asyncio.run(exercise())
    finally:
        running.close()
    assert held, "the window's timer never ran"
    assert isinstance(error, ThalovantClientKeyRejectedError), repr(error)


def _then(
    transport: Any, monkeypatch: pytest.MonkeyPatch, follow: Callable[[], Awaitable[Any]]
) -> list[asyncio.Future[Any]]:
    """Start *follow* at the moment the reader has noted how the session ended; returns what it started."""
    note = transport._note_refusal
    started: list[asyncio.Future[Any]] = []

    def note_and_follow(*args: Any, **kwargs: Any) -> None:
        note(*args, **kwargs)
        started.append(asyncio.ensure_future(follow()))

    monkeypatch.setattr(transport, "_note_refusal", note_and_follow)
    return started


def test_a_refusal_keeps_its_name_when_the_link_is_torn_down_under_the_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A redial or a disconnect that starts as the close arrives moves the transport on; the verdict stays."""

    async def exercise() -> BaseException:
        hub, identity = await _hub_that_refuses_from_afar(tmp_path, code=1008, reads=1)
        client = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"), auto_reconnect=False)
        try:
            await client.connect(timeout=10)
            transport = _transport(client)
            teardown = _then(transport, monkeypatch, lambda: transport._disconnect(retry_failed=False))
            with pytest.raises(ThalovantConnectionError) as caught:
                await asyncio.wait_for(transport.settle(), 10)
            await asyncio.gather(*teardown)
            return caught.value
        finally:
            await client.close()
            await hub.stop()

    error = asyncio.run(exercise())
    assert isinstance(error, ThalovantClientKeyRejectedError), repr(error)


def test_closing_the_client_does_not_hide_a_refusal_the_hub_already_sent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A close by the caller ends the wait quietly, but not once the hub has answered no."""

    async def exercise() -> BaseException:
        hub, identity = await _hub_that_refuses_from_afar(tmp_path, code=1008, reads=2)
        client = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"))
        try:
            await client.connect(timeout=10)
            closing = _then(_transport(client), monkeypatch, client.close)
            with pytest.raises(ThalovantConnectionError) as caught:
                await asyncio.wait_for(client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}), 20)
            await asyncio.gather(*closing)
            return caught.value
        finally:
            await client.close()
            await hub.stop()

    error = asyncio.run(exercise())
    assert isinstance(error, ThalovantClientKeyRejectedError), repr(error)


def test_a_refusal_read_before_the_send_looks_is_not_hidden_by_the_callers_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Written, refused, closed by the caller, and only then does the send look: it asks about its own session."""

    async def exercise() -> BaseException:
        hub, identity = await _hub_that_refuses_from_afar(tmp_path, code=1008, reads=2)
        client = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"))
        try:
            await client.connect(timeout=10)
            transport = _transport(client)
            noted = asyncio.Event()
            note = transport._note_refusal

            def note_and_tell(*args: Any, **kwargs: Any) -> None:
                note(*args, **kwargs)
                noted.set()

            monkeypatch.setattr(transport, "_note_refusal", note_and_tell)
            write = client._link.emit_event

            async def write_then_the_rest_happens_first(*args: Any, **kwargs: Any) -> Any:
                result = await write(*args, **kwargs)
                await asyncio.wait_for(noted.wait(), 5)  # the reader has the hub's close
                await client.close()  # and the caller hangs up
                return result

            monkeypatch.setattr(client._link, "emit_event", write_then_the_rest_happens_first)
            with pytest.raises(ThalovantConnectionError) as caught:
                await asyncio.wait_for(client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}), 20)
            return caught.value
        finally:
            await client.close()
            await hub.stop()

    error = asyncio.run(exercise())
    assert isinstance(error, ThalovantClientKeyRejectedError), repr(error)


def test_each_session_keeps_its_own_verdict(tmp_path: Path) -> None:
    """A second refused session does not take the first one's refusal from whoever still waits on it."""

    async def exercise() -> tuple[BaseException, BaseException, bool]:
        hub, identity = await _hub_that_refuses_from_afar(tmp_path, code=1008, reads=1)
        client = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"), auto_reconnect=False)
        try:
            transport = _transport(client)
            verdicts = []
            for _ in range(2):
                await client.connect(timeout=10)
                verdicts.append(transport.verdict())
                await asyncio.wait_for(verdicts[-1].settled.wait(), 5)
                await client.close()
            first, second = verdicts
            with pytest.raises(ThalovantConnectionError) as of_the_first:
                await transport.settle(first)
            with pytest.raises(ThalovantConnectionError) as of_the_second:
                await transport.settle(second)
            return of_the_first.value, of_the_second.value, first is second
        finally:
            await client.close()
            await hub.stop()

    of_the_first, of_the_second, same = asyncio.run(exercise())
    assert not same
    assert isinstance(of_the_first, ThalovantClientKeyRejectedError), repr(of_the_first)
    assert isinstance(of_the_second, ThalovantClientKeyRejectedError), repr(of_the_second)
    assert of_the_first is not of_the_second


def test_another_sends_cleanup_before_a_redial_is_not_the_caller_closing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One send waits for the hub; another fails its dial and cleans up through ``close()``. Nobody hung up."""

    async def exercise() -> tuple[BaseException, BaseException]:
        hub = FakeHub()
        await hub.start()
        client = AsyncThalovantClient(hub.identity(hub.register()), noise_state_dir=str(tmp_path / "noise"))
        try:
            await client.connect(timeout=10)
            waiting = asyncio.ensure_future(client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}))
            session = await asyncio.wait_for(hub.new_session.get(), 5)
            await asyncio.wait_for(session.received.get(), 5)  # written, and now waiting out the window
            assert not waiting.done()

            async def nobody_answers(*_args: Any, **_kwargs: Any) -> None:
                raise ThalovantConnectionError("nobody answered the dial")

            # Stands in for a link that dropped and a hub that is now away.
            monkeypatch.setattr(client, "connect", nobody_answers)
            with pytest.raises(ThalovantConnectionError) as second:
                await asyncio.wait_for(client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}), 20)
            with pytest.raises(ThalovantConnectionError) as first:
                await asyncio.wait_for(waiting, 5)
            return first.value, second.value
        finally:
            await client.close()
            await hub.stop()

    first, second = asyncio.run(exercise())
    assert "before the hub had confirmed the session" in str(first), repr(first)
    assert not isinstance(second, ThalovantHubRefusedError), repr(second)


async def _hub_whose_close_takes_a_round_trip(tmp_path: Path, *, delay: float) -> tuple[FakeHub, Any]:
    """A hub that refuses with no status and ends the connection only later, as Tornado does over a network."""
    hub, identity = await _hub_that_pinned_another_key(tmp_path, code=None, reads=1)
    hub.key_refusal_delay = delay
    hub.key_refusal_linger = 0.6
    return hub, identity


def test_a_close_the_socket_is_still_answering_when_the_window_ends_is_waited_for(tmp_path: Path) -> None:
    """A close with no status is handed over only when the hub ends the connection; the window ends before."""

    async def exercise() -> BaseException:
        hub, identity = await _hub_whose_close_takes_a_round_trip(
            tmp_path, delay=_hive.REFUSAL_SETTLE_MS / 1000 - 0.1
        )
        client = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"), auto_reconnect=False)
        try:
            with pytest.raises(ThalovantConnectionError) as caught:
                await asyncio.wait_for(client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}), 20)
            return caught.value
        finally:
            await client.close()
            await hub.stop()

    error = asyncio.run(exercise())
    assert isinstance(error, ThalovantClientKeyRejectedError), repr(error)


def test_a_write_that_finds_the_socket_closing_waits_for_the_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The socket has the hub's close and has not handed it over: "not connected" is not the answer."""

    async def exercise() -> BaseException:
        hub, identity = await _hub_whose_close_takes_a_round_trip(tmp_path, delay=0.1)
        client = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"), auto_reconnect=False)
        try:
            await client.connect(timeout=10)
            await asyncio.sleep(0.3)  # the close is in; the connection is not over yet
            assert not _transport(client).verdict().settled.is_set()

            async def already_connected(*_args: Any, **_kwargs: Any) -> None:
                """The send's own connect() found the link up a moment ago."""

            monkeypatch.setattr(client, "connect", already_connected)
            with pytest.raises(ThalovantConnectionError) as caught:
                await asyncio.wait_for(client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}), 20)
            return caught.value
        finally:
            await client.close()
            await hub.stop()

    error = asyncio.run(exercise())
    assert isinstance(error, ThalovantClientKeyRejectedError), repr(error)


def test_a_write_that_fails_on_the_closing_socket_leaves_the_verdict_to_the_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The link looked up when the write began and the socket was closing when it ran: still the hub's reason."""

    async def exercise() -> BaseException:
        hub, identity = await _hub_whose_close_takes_a_round_trip(tmp_path, delay=0.1)
        client = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"), auto_reconnect=False)
        try:
            await client.connect(timeout=10)
            transport = _transport(client)
            live = transport._require_live()  # what a send holds once it has found the link up
            await asyncio.sleep(0.3)  # the close is in; the connection is not over yet
            assert not transport.verdict().settled.is_set()

            async def already_connected(*_args: Any, **_kwargs: Any) -> None:
                """The send's own connect() found the link up a moment ago."""

            monkeypatch.setattr(client, "connect", already_connected)
            monkeypatch.setattr(transport, "_require_live", lambda: live)
            with pytest.raises(ThalovantConnectionError) as caught:
                await asyncio.wait_for(client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}), 20)
            return caught.value
        finally:
            await client.close()
            await hub.stop()

    error = asyncio.run(exercise())
    assert isinstance(error, ThalovantClientKeyRejectedError), repr(error)


def test_health_is_not_ok_for_a_session_the_hub_has_not_confirmed(tmp_path: Path) -> None:
    """A redial can put a new, unjudged session under a health check that waited on the one before."""

    async def exercise() -> tuple[ThalovantHealth, ThalovantHealth]:
        hub = FakeHub()
        await hub.start()
        client = AsyncThalovantClient(hub.identity(hub.register()), noise_state_dir=str(tmp_path / "noise"))
        try:
            await client.connect(timeout=10)
            assert not _transport(client).verdict().settled.is_set()
            # The snapshot of a link that is up, before the hub's verdict on it is in.
            unjudged = client._confirmed_health()
            confirmed = await asyncio.wait_for(client.healthcheck(), 5)
            return unjudged, confirmed
        finally:
            await client.close()
            await hub.stop()

    unjudged, confirmed = asyncio.run(exercise())
    assert unjudged.connected and unjudged.handshake_complete
    assert not unjudged.ok and "not confirmed" in (unjudged.last_error or "")
    assert confirmed.ok and confirmed.last_error is None


def test_a_refusal_read_after_the_next_dial_began_still_names_the_key(tmp_path: Path) -> None:
    """The next dial resets the protocol; what the session before it was refused for is kept with that session."""

    async def exercise() -> BaseException:
        hub, identity = await _hub_that_refuses_from_afar(tmp_path, code=1008, reads=1)
        client = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"), auto_reconnect=False)
        try:
            await client.connect(timeout=10)
            transport = _transport(client)
            verdict = transport.verdict()
            transport._protocol.reset()  # what a new dial does first, before the old reader has the close
            with pytest.raises(ThalovantConnectionError) as caught:
                await asyncio.wait_for(transport.settle(verdict), 10)
            return caught.value
        finally:
            await client.close()
            await hub.stop()

    error = asyncio.run(exercise())
    assert isinstance(error, ThalovantClientKeyRejectedError), repr(error)
    assert error.key_folder == str(tmp_path / "tool")


def test_a_link_opened_on_another_event_loop_is_not_waited_for_for_ever(tmp_path: Path) -> None:
    """The window's timer belongs to the loop that opened the link; on another loop nothing would end the wait."""
    running = HubThread()
    first_loop = asyncio.new_event_loop()
    try:
        client = AsyncThalovantClient(
            running.hub.identity(running.hub.register()), noise_state_dir=str(tmp_path / "noise"), auto_reconnect=False
        )
        first_loop.run_until_complete(client.connect(timeout=10))
        try:

            async def exercise() -> tuple[ThalovantHealth, float]:
                started = time.monotonic()
                with pytest.raises(ThalovantConnectionError):
                    await asyncio.wait_for(_transport(client).settle(), 5)
                health = await asyncio.wait_for(client.healthcheck(), 5)
                return health, time.monotonic() - started

            health, took = asyncio.run(exercise())
        finally:
            first_loop.run_until_complete(client.close())
    finally:
        first_loop.close()
        running.close()
    assert took < 2
    # Nor is it called healthy: nothing on this loop could have confirmed it.
    assert health.connected and not health.ok
    assert "another event loop" in (health.last_error or "")


def test_a_dial_that_never_started_is_not_given_the_last_sessions_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first send was refused. The second never reached the hub: that is another failure."""

    async def exercise() -> tuple[BaseException, BaseException]:
        hub, identity = await _hub_that_pinned_another_key(tmp_path, code=1008, reads=2)
        client = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"), auto_reconnect=False)
        try:
            with pytest.raises(ThalovantConnectionError) as refused:
                await asyncio.wait_for(client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}), 20)

            async def no_dial(*_args: Any, **_kwargs: Any) -> None:
                raise ThalovantConnectionError("A connection lifecycle operation is already in progress.")

            monkeypatch.setattr(client, "connect", no_dial)
            with pytest.raises(ThalovantConnectionError) as failed:
                await asyncio.wait_for(client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}), 20)
            return refused.value, failed.value
        finally:
            await client.close()
            await hub.stop()

    refused, failed = asyncio.run(exercise())
    assert isinstance(refused, ThalovantClientKeyRejectedError), repr(refused)
    assert not isinstance(failed, ThalovantHubRefusedError), repr(failed)


def test_over_https_the_refusal_is_raised_as_it_is(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """HTTPS answers each request, so connect() already knew; emit wrapped it in a transport failure."""
    hub = HttpsHub(tmp_path)
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(hub.cert_path))

    async def exercise() -> BaseException:
        identity = hub.identity()
        options: dict[str, Any] = {"protocol": "https", "connect_timeout": 3, "handshake_timeout": 3}
        satellite = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "satellite"), **options)
        await satellite.connect(timeout=10)
        await satellite.close()
        client = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"), **options)
        try:
            with pytest.raises(ThalovantConnectionError) as caught:
                await asyncio.wait_for(client.emit("ovos.utterance.handle", {"utterances": [UTTERANCE]}), 30)
            return caught.value
        finally:
            await client.close()

    try:
        error = asyncio.run(exercise())
    finally:
        hub.close()
    assert isinstance(error, ThalovantClientKeyRejectedError), repr(error)
    assert error.key_folder == str(tmp_path / "tool")


# -- health and doctor: the same link, asked about instead of written to --------------


async def _hub_that_refuses_from_afar(tmp_path: Path, *, code: int | None, reads: int) -> tuple[FakeHub, Any]:
    """The same hub for a client that only waits: its close takes a moment to arrive."""
    hub, identity = await _hub_that_pinned_another_key(tmp_path, code=code, reads=reads)
    hub.key_refusal_delay = 0.2
    return hub, identity


@pytest.mark.parametrize("reads", [1, 0], ids=["close after connect() returned", "close as the handshake ends"])
@pytest.mark.parametrize("code", [1008, None], ids=["closed with 1008", "closed with no status"])
def test_healthcheck_raises_the_refusal_instead_of_a_healthy_link(tmp_path: Path, code: int | None, reads: int) -> None:
    """``connect()`` had returned, so the snapshot said connected, handshake complete, ok."""

    async def exercise() -> BaseException:
        hub, identity = await _hub_that_refuses_from_afar(tmp_path, code=code, reads=reads)
        client = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"), auto_reconnect=False)
        try:
            with pytest.raises(ThalovantConnectionError) as caught:
                await asyncio.wait_for(client.healthcheck(), 20)
            return caught.value
        finally:
            await client.close()
            await hub.stop()

    error = asyncio.run(exercise())
    assert isinstance(error, ThalovantClientKeyRejectedError), repr(error)
    assert error.key_folder == str(tmp_path / "tool")


def test_the_sync_healthcheck_and_doctor_say_it_too(tmp_path: Path) -> None:
    hub = HubThread()
    try:
        _pair_another_program(hub, tmp_path, reads=1)
        hub.hub.key_refusal_delay = 0.2
        client = ThalovantClient(
            hub.hub.identity(hub.hub.clients["hub-access"]), noise_state_dir=str(tmp_path / "tool"),
            auto_reconnect=False,
        )
        try:
            with pytest.raises(ThalovantClientKeyRejectedError):
                client.healthcheck()
            report = client.doctor()
        finally:
            client.close()
    finally:
        hub.close()
    checks = {check.name: check for check in report.checks}
    assert not report.ok
    assert not checks["connect"].ok
    assert checks["connect"].detail.startswith("The hub refused this client's Noise key")
    assert "Re-pair, or share the key folder" in checks["connect"].detail
    assert not checks["transport"].ok


def test_the_sync_healthcheck_asks_a_transport_of_the_callers_on_the_callers_thread() -> None:
    """As before this change: such a transport may block there, or take a lock its own thread holds."""
    asked_on: list[int] = []

    class Transport(FakeTransport):
        """A caller's transport that notes which thread asks for its health."""

        def healthcheck(self) -> ThalovantHealth:
            asked_on.append(threading.get_ident())
            return super().healthcheck()

    client = ThalovantClient(client_identity(), transport=Transport())
    try:
        assert client.healthcheck().connected
    finally:
        client.close()
    assert asked_on == [threading.get_ident()]


def test_doctor_fails_its_connect_check_on_a_refused_link(tmp_path: Path) -> None:
    """It said ``connect: ok - connected and handshake completed`` and the report was ok."""

    async def exercise() -> Any:
        hub, identity = await _hub_that_refuses_from_afar(tmp_path, code=1008, reads=1)
        client = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "tool"), auto_reconnect=False)
        try:
            return await asyncio.wait_for(client.doctor(), 30)
        finally:
            await client.close()
            await hub.stop()

    report = asyncio.run(exercise())
    checks = {check.name: check for check in report.checks}
    assert not report.ok
    assert checks["identity"].ok and checks["endpoint"].ok
    assert not checks["connect"].ok
    assert checks["connect"].detail.startswith("The hub refused this client's Noise key")
    assert str(tmp_path / "tool") in checks["connect"].detail
    assert not checks["transport"].ok


def test_a_first_healthcheck_waits_out_the_window_and_the_next_does_not(tmp_path: Path) -> None:
    """First contact is XX and the hub is silent: the link is healthy once it was kept for the window."""

    async def exercise() -> tuple[float, bool, bool, float, Any]:
        hub = FakeHub()
        await hub.start()
        identity = hub.identity(hub.register())
        first = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "noise"))
        second = AsyncThalovantClient(identity, noise_state_dir=str(tmp_path / "noise"))
        try:
            await first.connect(timeout=10)
            connected = time.monotonic()
            unsure = not _transport(first).accepted.is_set()
            health = await asyncio.wait_for(first.healthcheck(), 20)
            waited = time.monotonic() - connected
            again = time.monotonic()
            await asyncio.wait_for(first.healthcheck(), 20)
            repeat = time.monotonic() - again
            await first.close()
            # The same key again is KK: the hub's answer was its acceptance.
            await second.connect(timeout=10)
            paired = _transport(second).accepted.is_set()
            return waited, unsure, paired, repeat, health
        finally:
            await first.close()
            await second.close()
            await hub.stop()

    waited, unsure, paired, repeat, health = asyncio.run(exercise())
    assert unsure and paired
    assert health.ok and health.connected and health.handshake_complete
    assert waited >= _hive.REFUSAL_SETTLE_MS / 1000 - 0.1
    assert repeat < _hive.REFUSAL_SETTLE_MS / 1000 / 2


def test_healthcheck_does_not_call_a_drop_a_refusal_nor_healthy(tmp_path: Path) -> None:
    """A hub in trouble (1011) right after the handshake: not ok, and not a verdict on the key."""

    async def exercise() -> Any:
        hub = FakeHub()
        await hub.start()
        hub.close_after_handshake = True
        hub.close_after_handshake_code = 1011
        client = AsyncThalovantClient(
            hub.identity(hub.register()), noise_state_dir=str(tmp_path / "noise"), auto_reconnect=False
        )
        try:
            return await asyncio.wait_for(client.healthcheck(), 20)
        except ThalovantConnectionError as error:
            return error
        finally:
            await client.close()
            await hub.stop()

    outcome = asyncio.run(exercise())
    if isinstance(outcome, BaseException):
        # The close won the race against connect(), which raised it as before.
        assert not isinstance(outcome, ThalovantHubRefusedError), repr(outcome)
    else:
        assert not outcome.ok and not outcome.connected


# -- the command line -----------------------------------------------------------------


@pytest.fixture
def hub() -> Any:
    running = HubThread()
    yield running
    running.close()


def _identity_file(hub: HubThread, directory: Path) -> Path:
    """An identity file for *hub*; the CLI keeps its key in ``hivemind`` beside it."""
    record = hub.hub.clients.get("hub-access") or hub.hub.register()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "identity.json"
    path.write_text(json.dumps({
        "access_key": record.access_key, "password": record.password, "site_id": "site",
        "default_master": "https://127.0.0.1", "default_port": hub.hub.port,
        "data_plane_endpoints": {"wss": hub.hub.url},
        "protocols": {"wss": True, "http": False},
    }), encoding="utf-8")
    path.chmod(0o600)
    return path


def _pair_another_program(hub: HubThread, tmp_path: Path, *, reads: int = 2) -> None:
    """The hub pins the key of a program that keeps it somewhere else."""
    record = hub.hub.register()
    satellite = ThalovantClient(
        hub.hub.identity(record), noise_state_dir=str(tmp_path / "satellite"), auto_reconnect=False
    )
    satellite.connect(timeout=10)
    satellite.close()
    hub.hub.key_refusal_code = 1008
    hub.hub.key_refusal_reads = reads


COMMANDS = {
    "emit": ["emit", "ovos.utterance.handle", "--data", json.dumps({"utterances": [UTTERANCE]})],
    "emit an utterance": ["emit", "recognizer_loop:utterance", "--data", json.dumps({"utterances": [UTTERANCE]})],
    "utter": ["utter", UTTERANCE, "--lang", "fr-ca"],
}


@pytest.mark.parametrize("command", COMMANDS.values(), ids=COMMANDS.keys())
def test_cli_does_not_say_sent_when_the_hub_refused(
    hub: HubThread, tmp_path: Path, capsys: pytest.CaptureFixture[str], command: list[str]
) -> None:
    _pair_another_program(hub, tmp_path)
    identity = _identity_file(hub, tmp_path / "tool")

    result = cli.main(["--identity", str(identity), *command])

    printed = capsys.readouterr()
    assert result == 1
    assert printed.out == ""
    assert printed.err.startswith("thalovant: The hub refused this client's Noise key")
    assert str(tmp_path / "tool" / "hivemind") in printed.err
    assert "Re-pair, or share the key folder" in printed.err
    assert hub.hub.sessions == [] and hub.hub.dropped_after_refusal == 2


@pytest.mark.parametrize("reads", [2, 0], ids=["close after the frame", "close before the frame"])
@pytest.mark.parametrize("command", [COMMANDS["emit"], COMMANDS["utter"]], ids=["emit", "utter"])
def test_cli_json_says_not_sent_and_why(
    hub: HubThread, tmp_path: Path, capsys: pytest.CaptureFixture[str], command: list[str], reads: int
) -> None:
    _pair_another_program(hub, tmp_path, reads=reads)
    identity = _identity_file(hub, tmp_path / "tool")

    result = cli.main(["--identity", str(identity), "--json", *command])

    printed = capsys.readouterr()
    assert result == 1
    answer = json.loads(printed.out)
    assert answer["sent"] is False
    assert answer["error"] == "ThalovantClientKeyRejectedError"
    assert "Re-pair, or share the key folder" in answer["message"]
    assert printed.err == f"thalovant: {answer['message']}\n"


@pytest.mark.parametrize("command", COMMANDS.values(), ids=COMMANDS.keys())
def test_cli_says_sent_when_the_hub_has_it(
    hub: HubThread, tmp_path: Path, capsys: pytest.CaptureFixture[str], command: list[str]
) -> None:
    identity = _identity_file(hub, tmp_path / "tool")

    result = cli.main(["--identity", str(identity), *command])

    printed = capsys.readouterr()
    assert (result, printed.out, printed.err) == (0, "sent\n", "")
    session = hub.session()
    received = hub.call(lambda: asyncio.wait_for(session.received.get(), 5))
    expected = command[1] if command[0] == "emit" else "recognizer_loop:utterance"
    assert received["payload"]["type"] == expected
    assert received["payload"]["data"]["utterances"] == [UTTERANCE]


def test_cli_json_says_sent(hub: HubThread, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    identity = _identity_file(hub, tmp_path / "tool")

    result = cli.main(["--identity", str(identity), "--json", *COMMANDS["utter"]])

    printed = capsys.readouterr()
    assert result == 0
    assert json.loads(printed.out) == {"sent": True}
    assert printed.err == ""


def test_cli_json_reports_a_bad_argument_as_not_sent(
    hub: HubThread, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    identity = _identity_file(hub, tmp_path / "tool")

    result = cli.main(["--identity", str(identity), "--json", "emit", "custom.event", "--data", "[1]"])

    printed = capsys.readouterr()
    assert result == 1
    assert json.loads(printed.out) == {
        "sent": False, "error": "ValueError", "message": "--data must be a JSON object",
    }
    assert printed.err == "thalovant: --data must be a JSON object\n"


def test_cli_json_keeps_one_result_when_closing_fails(
    hub: HubThread, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The send was confirmed and said so; a close that fails afterwards does not add a second verdict."""
    identity = _identity_file(hub, tmp_path / "tool")
    close = ThalovantClient.close

    def close_then_fail(self: ThalovantClient, *args: Any, **kwargs: Any) -> None:
        close(self, *args, **kwargs)
        raise ThalovantConnectionError("the hub did not acknowledge the disconnect")

    monkeypatch.setattr(ThalovantClient, "close", close_then_fail)

    result = cli.main(["--identity", str(identity), "--json", *COMMANDS["emit"]])

    printed = capsys.readouterr()
    assert result == 1
    assert json.loads(printed.out) == {"sent": True}
    assert printed.err == "thalovant: the hub did not acknowledge the disconnect\n"


DIAGNOSTICS = {"health": ["health"], "doctor": ["doctor"]}


@pytest.mark.parametrize("reads", [1, 0], ids=["close after connect() returned", "close as the handshake ends"])
def test_cli_health_says_failed_and_why_on_a_refused_link(
    hub: HubThread, tmp_path: Path, capsys: pytest.CaptureFixture[str], reads: int
) -> None:
    """It printed ``ok`` and exited 0 when the close had not arrived yet."""
    _pair_another_program(hub, tmp_path, reads=reads)
    hub.hub.key_refusal_delay = 0.2
    identity = _identity_file(hub, tmp_path / "tool")

    result = cli.main(["--identity", str(identity), "health"])

    printed = capsys.readouterr()
    lines = printed.out.splitlines()
    assert result == 1
    assert lines[:4] == ["failed", "connected=False", "handshake_complete=False", "transport_alive=False"]
    assert lines[4].startswith("last_error=The hub refused this client's Noise key")
    assert str(tmp_path / "tool" / "hivemind") in lines[4]
    assert "Re-pair, or share the key folder" in lines[4]
    assert printed.err == ""


@pytest.mark.parametrize("reads", [1, 0], ids=["close after connect() returned", "close as the handshake ends"])
def test_cli_health_json_names_the_refusal(
    hub: HubThread, tmp_path: Path, capsys: pytest.CaptureFixture[str], reads: int
) -> None:
    _pair_another_program(hub, tmp_path, reads=reads)
    hub.hub.key_refusal_delay = 0.2
    identity = _identity_file(hub, tmp_path / "tool")

    result = cli.main(["--identity", str(identity), "--json", "health"])

    said = json.loads(capsys.readouterr().out)
    assert result == 1
    assert said["ok"] is False and said["connected"] is False and said["handshake_complete"] is False
    assert said["error"] == "ThalovantClientKeyRejectedError"
    assert said["last_error"].startswith("The hub refused this client's Noise key")


@pytest.mark.parametrize("reads", [1, 0], ids=["close after connect() returned", "close as the handshake ends"])
@pytest.mark.parametrize("as_json", [False, True], ids=["text", "json"])
def test_cli_doctor_fails_on_a_refused_link(
    hub: HubThread, tmp_path: Path, capsys: pytest.CaptureFixture[str], reads: int, as_json: bool
) -> None:
    """It printed ``Thalovant doctor: ok`` with ``connect: ok - connected and handshake completed``."""
    _pair_another_program(hub, tmp_path, reads=reads)
    hub.hub.key_refusal_delay = 0.2
    identity = _identity_file(hub, tmp_path / "tool")

    result = cli.main(["--identity", str(identity), *(["--json"] if as_json else []), "doctor"])

    printed = capsys.readouterr()
    assert result == 1
    assert printed.err == ""
    if as_json:
        said = json.loads(printed.out)
        checks = {check["name"]: check for check in said["checks"]}
        assert said["ok"] is False
        assert checks["identity"]["ok"] and checks["endpoint"]["ok"]
        assert checks["connect"]["ok"] is False
        assert checks["connect"]["detail"].startswith("The hub refused this client's Noise key")
    else:
        lines = printed.out.splitlines()
        assert lines[0] == "Thalovant doctor: failed"
        connect = next(line for line in lines if line.startswith("- connect:"))
        assert connect.startswith("- connect: failed")
        assert "The hub refused this client's Noise key" in connect
        assert "Re-pair, or share the key folder" in connect


def test_cli_health_and_doctor_say_ok_as_before_when_the_hub_has_the_link(
    hub: HubThread, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    identity = _identity_file(hub, tmp_path / "tool")

    health = cli.main(["--identity", str(identity), "health"])
    said_health = capsys.readouterr()
    doctor = cli.main(["--identity", str(identity), "doctor"])
    said_doctor = capsys.readouterr()
    as_json = cli.main(["--identity", str(identity), "--json", "health"])
    said_json = json.loads(capsys.readouterr().out)

    assert (health, said_health.out, said_health.err) == (
        0, "ok\nconnected=True\nhandshake_complete=True\ntransport_alive=True\n", "",
    )
    lines = said_doctor.out.splitlines()
    assert doctor == 0 and said_doctor.err == ""
    assert lines[0] == "Thalovant doctor: ok"
    assert [line.split(":")[0] for line in lines[1:]] == ["- identity", "- endpoint", "- connect", "- transport"]
    assert lines[3].endswith("- connected and handshake completed")
    assert lines[4].endswith("- polling thread alive")
    assert as_json == 0
    assert sorted(said_json) == [
        "connected", "connection", "handshake_complete", "last_error", "ok", "transport_alive",
    ]
    assert said_json["ok"] is True


def test_cli_doctor_reports_a_hub_that_is_away(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The doctor opens the connection itself, so a failed dial is a failed check, not a bare error."""
    gone = HubThread()
    try:
        identity = _identity_file(gone, tmp_path / "tool")
    finally:
        gone.close()

    result = cli.main(["--identity", str(identity), "doctor"])

    printed = capsys.readouterr()
    lines = printed.out.splitlines()
    assert result == 1
    assert lines[0] == "Thalovant doctor: failed"
    assert lines[1].startswith("- identity: ok") and lines[2].startswith("- endpoint: ok")
    assert lines[3].startswith("- connect: failed")
