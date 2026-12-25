"""One deadline and one recovery window for a question, through every layer it crosses.

The hub is the in-process one of ``fake_hub.py``; the sessions that need no
hub use a client written here.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from types import SimpleNamespace
from typing import Any

import pytest

from test_question_over_a_dropped_link import back_after, client_for, noticed, running
from thalovant import (
    AsyncHubSession,
    AsyncThalovantClient,
    HubSession,
    ThalovantClient,
    ThalovantConnectionError,
    ThalovantTimeoutError,
)

FAILURES = (ThalovantConnectionError, ThalovantTimeoutError)


async def send_lock(client: AsyncThalovantClient) -> asyncio.Lock:
    """The lock another message would hold while it is being written."""
    transport = client._link.transport
    if transport._send_lock is None:
        transport._send_lock = asyncio.Lock()
    return transport._send_lock


def test_a_question_behind_another_message_is_not_written_after_its_timeout(tmp_path: Any) -> None:
    async def exercise() -> None:
        async with running() as hub:
            client = client_for(hub, tmp_path)
            try:
                assert (await client.ask("one", timeout=25)).text == "You said one"
                carrier = client._link.transport._carrier
                async with await send_lock(client):
                    started = time.monotonic()
                    with pytest.raises(ThalovantTimeoutError):
                        await client.ask("too late", timeout=0.4)
                    assert time.monotonic() - started < 1.5
                    await asyncio.sleep(0.1)
                await asyncio.sleep(0.4)
                assert hub.questions == ["one"]
                # The link was only busy: it is the same one, and it works.
                assert client._link.transport._carrier is carrier
                assert (await client.ask("two", timeout=5)).text == "You said two"
                assert client._link.transport._carrier is carrier
                assert hub.attempts == 1
            finally:
                await client.close()

    asyncio.run(exercise())


def test_a_question_given_up_while_it_stands_in_line_is_withdrawn(tmp_path: Any) -> None:
    async def exercise() -> None:
        async with running() as hub:
            client = client_for(hub, tmp_path)
            try:
                assert (await client.ask("one", timeout=25)).text == "You said one"
                carrier = client._link.transport._carrier
                async with await send_lock(client):
                    asking = asyncio.ensure_future(client.ask("never mind", timeout=20))
                    await asyncio.sleep(0.2)
                    asking.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await asking
                    await asyncio.sleep(0.1)
                    assert not client._connection_lock.locked()
                await asyncio.sleep(0.3)
                assert hub.questions == ["one"]
                assert client._link.transport._carrier is carrier
                assert (await client.ask("two", timeout=5)).text == "You said two"
                assert hub.attempts == 1
            finally:
                await client.close()

    asyncio.run(exercise())


def test_nothing_is_written_after_the_window_a_session_handed_over(tmp_path: Any) -> None:
    """The window ends while the question stands in line, long before its timeout."""
    from thalovant._question import AskBudget, QuestionWait

    async def exercise() -> None:
        async with running() as hub:
            client = client_for(hub, tmp_path)
            try:
                assert (await client.ask("one", timeout=25)).text == "You said one"
                carrier = client._link.transport._carrier
                budget = AskBudget(20)
                budget.window = QuestionWait(time.monotonic() + 20)
                budget.window.send_by = time.monotonic() + 0.4
                async with await send_lock(client):
                    started = time.monotonic()
                    with pytest.raises(ThalovantConnectionError):
                        await client.ask("too late", timeout=budget)
                    assert time.monotonic() - started < 1.5
                await asyncio.sleep(0.4)
                assert hub.questions == ["one"]
                assert client._link.transport._carrier is carrier
                assert client._link_proven, "the link that is up was put in doubt"
            finally:
                await client.close()

    asyncio.run(exercise())


def test_a_question_that_times_out_in_line_does_not_drop_the_sessions_link(tmp_path: Any) -> None:
    async def exercise() -> None:
        async with running() as hub:
            session = AsyncHubSession.for_identity(
                hub.identity(hub.register()), noise_state_dir=str(tmp_path / "noise"),
                reply_settle_seconds=0.05,
            )
            try:
                assert (await session.ask("one", timeout=25)).text == "You said one"
                held = session.client
                async with await send_lock(held):
                    with pytest.raises(ThalovantTimeoutError):
                        await session.ask("too late", timeout=0.3)
                assert session.client is held
                assert (await session.ask("two", timeout=5)).text == "You said two"
                assert hub.questions == ["one", "two"] and hub.attempts == 1
            finally:
                await session.close()

    asyncio.run(exercise())


def cut_before_the_first_byte(client: AsyncThalovantClient) -> None:
    """The next question finds its link ready, and the socket goes before it is written."""
    transport = client._link.transport
    real = transport.emit_event

    async def cut_first(event_type: str, data: Any, context: Any) -> Any:
        transport.emit_event = real
        await transport._carrier.close_socket()
        return await real(event_type, data, context)

    transport.emit_event = cut_first


@pytest.mark.parametrize("away", [0.0, 1.5])
def test_an_async_session_sends_a_question_whose_link_died_before_its_first_byte(
    tmp_path: Any, away: float,
) -> None:
    """With ``auto_reconnect=False`` the client makes one attempt; the session makes the next."""

    async def exercise() -> None:
        async with running() as hub:
            session = AsyncHubSession.for_identity(
                hub.identity(hub.register()), noise_state_dir=str(tmp_path / "noise"),
                reply_settle_seconds=0.05, auto_reconnect=False,
            )
            try:
                assert (await session.ask("one", timeout=25)).text == "You said one"
                cut_before_the_first_byte(session.client)
                asking = asyncio.ensure_future(session.ask("éteins la lumière de Zoé", timeout=12))
                if away:
                    await hub.go_away()
                    await back_after(hub, away)
                assert (await asking).text == "You said éteins la lumière de Zoé"
                assert hub.questions == ["one", "éteins la lumière de Zoé"]
            finally:
                await session.close()

    asyncio.run(exercise())


def test_a_session_sends_a_question_whose_link_died_before_its_first_byte(tmp_path: Any) -> None:
    async def exercise() -> None:
        async with running() as hub:
            identity = hub.identity(hub.register())

            def connect() -> ThalovantClient:
                client = ThalovantClient(
                    identity, noise_state_dir=str(tmp_path / "noise"),
                    reply_settle_seconds=0.05, auto_reconnect=False,
                )
                client.connect()
                return client

            session = HubSession(connect, warm=False)
            try:
                assert (await asyncio.to_thread(session.ask, "one", timeout=25)).text == "You said one"
                cut_before_the_first_byte(session._client._core)
                reply = await asyncio.to_thread(session.ask, "two", timeout=12)
                assert reply.text == "You said two"
                assert hub.questions == ["one", "two"]
            finally:
                await asyncio.to_thread(session.close)

    asyncio.run(exercise())


def test_a_session_never_sends_again_what_the_hub_received(tmp_path: Any) -> None:
    async def exercise() -> None:
        async with running() as hub:
            session = AsyncHubSession.for_identity(
                hub.identity(hub.register()), noise_state_dir=str(tmp_path / "noise"),
                reply_settle_seconds=0.05, auto_reconnect=False,
            )
            try:
                assert (await session.ask("one", timeout=25)).text == "You said one"
                hub.cut_on_question = True
                with pytest.raises(FAILURES):
                    await session.ask("set a timer", timeout=5)
                hub.cut_on_question = False
                await asyncio.sleep(1.0)
                assert hub.questions == ["one", "set a timer"]
            finally:
                await session.close()

    asyncio.run(exercise())


def test_retiring_the_old_link_does_not_outlast_the_window(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("thalovant._question.WINDOW_SECONDS", 1.0)

    async def exercise() -> None:
        async with running() as hub:
            client = client_for(hub, tmp_path)
            assert (await client.ask("one", timeout=25)).text == "You said one"
            transport = client._link.transport
            real = transport.disconnect
            release = asyncio.Event()

            async def slow() -> None:
                await release.wait()
                await real()

            monkeypatch.setattr(transport, "disconnect", slow)
            cut_before_the_first_byte(client)
            started = time.monotonic()
            try:
                with pytest.raises(ThalovantConnectionError):
                    await asyncio.wait_for(client.ask("two", timeout=30), 6)
                assert time.monotonic() - started < 3
                assert hub.questions == ["one"]
            finally:
                release.set()
                await client.close()

    asyncio.run(exercise())


class Fake:
    """A client that does what it is told, for the sessions' own bookkeeping."""

    def __init__(self, ask: Callable[..., Any] | None = None, close: Callable[[], None] | None = None) -> None:
        self.asked: list[dict[str, Any]] = []
        self.phase = "ready"
        self._ask = ask or (lambda **_: "ok")
        self._close = close or (lambda: None)

    def on(self, _name: str, _handler: Any) -> None: ...

    def connection_info(self) -> Any:
        return SimpleNamespace(phase=self.phase)

    def ask(self, _text: str, **kwargs: Any) -> Any:
        self.asked.append(kwargs)
        return self._ask(**kwargs)

    def close(self) -> None:
        self._close()


def test_a_wait_behind_another_call_is_taken_out_of_the_questions_timeout() -> None:
    first_in = threading.Event()

    def ask(**_: Any) -> str:
        if not first_in.is_set():
            first_in.set()
            time.sleep(0.6)
        return "ok"

    client = Fake(ask)
    session = HubSession(lambda: client, warm=False)
    try:
        other = threading.Thread(target=session.ask, args=("first",), kwargs={"timeout": 5}, daemon=True)
        other.start()
        assert first_in.wait(5)
        assert session.ask("second", timeout=1.5) == "ok"
        other.join(5)
        assert client.asked[1]["timeout"] < 1.1
    finally:
        session.close()


def test_a_dead_link_that_is_slow_to_close_is_not_the_questions_time() -> None:
    release = threading.Event()
    dead = Fake(close=lambda: (release.wait(10), None)[1])
    session = HubSession(lambda: dead, warm=False)
    try:
        assert session.ask("one", timeout=5) == "ok"
        dead.phase = "closed"
        started = time.monotonic()
        with pytest.raises(FAILURES):
            session.ask("two", timeout=0.5)
        assert time.monotonic() - started < 2
        assert len(dead.asked) == 1
    finally:
        release.set()
        session.close()


def test_the_window_a_session_opened_goes_on_in_the_client() -> None:
    client, dials = Fake(), []

    def connect() -> Fake:
        dials.append(time.monotonic())
        if len(dials) == 1:
            raise ThalovantConnectionError("connection refused")
        return client

    session = HubSession(connect, warm=False)
    session._link_proven = True
    try:
        assert session.ask("hi", timeout=30) == "ok"
        window = client.asked[0]["timeout"].window
        assert window.send_by == pytest.approx(dials[0] + 6.0, abs=0.5)
        assert 29 < client.asked[0]["timeout"] < 30
    finally:
        session.close()


def test_a_window_the_client_spent_is_not_opened_again_by_the_session() -> None:
    from thalovant._question import QuestionWait, unsent

    def ask(**_: Any) -> Any:
        spent = QuestionWait(time.monotonic() + 30)
        spent.send_by = time.monotonic()
        raise unsent(ThalovantConnectionError("the link never came back"), spent)

    client = Fake(ask)
    session = HubSession(lambda: client, warm=False)
    try:
        with pytest.raises(ThalovantConnectionError):
            session.ask("hi", timeout=30)
        assert len(client.asked) == 1
    finally:
        session.close()


def test_a_wait_that_expires_as_the_link_comes_back_leaves_it_proven() -> None:
    """The dial ends between the end of the wait and what the question makes of it."""
    release = threading.Event()
    client = Fake()

    def connect() -> Fake:
        release.wait(10)
        return client

    session = HubSession(connect, warm=False)
    session._link_proven = True
    real = session._await

    def expires_just_too_soon(dial: Any, until: float | None) -> Any:
        try:
            return real(dial, time.monotonic() + 0.2)
        except ThalovantTimeoutError:
            release.set()
            with session._changed:
                assert session._changed.wait_for(lambda: dial.done, 5)
            raise

    session._await = expires_just_too_soon  # type: ignore[method-assign]
    try:
        session.warm()  # so that the question joins a dial, inside its window
        with pytest.raises(ThalovantTimeoutError):
            session.ask("hi", timeout=30)
        assert session.held and session._link_proven
    finally:
        release.set()
        session.close()


def test_the_pause_before_another_look_does_not_outlast_the_question(monkeypatch: pytest.MonkeyPatch) -> None:
    """Closing the second dead link takes the rest of the time; no pause is added to it."""
    from thalovant._question import unsent

    monkeypatch.setattr("thalovant._question.PAUSES_SECONDS", (2.0,))

    async def exercise() -> None:
        release = asyncio.Event()
        made: list[Any] = []

        class Dead:
            def __init__(self) -> None:
                self.number = len(made)
                made.append(self)

            def connection_info(self) -> Any:
                return SimpleNamespace(phase="ready")

            async def ask(self, _text: str, **_: Any) -> Any:
                raise unsent(ThalovantConnectionError("the link closed first"), None)

            async def close(self) -> None:
                if self.number:
                    await release.wait()

        async def connect() -> Dead:
            return Dead()

        session = AsyncHubSession(connect)
        started = time.monotonic()
        try:
            with pytest.raises(FAILURES):
                await session.ask("hi", timeout=1.0)
            assert time.monotonic() - started < 1.5
            assert len(made) == 2
        finally:
            release.set()
            await session.close()

    asyncio.run(exercise())


def test_a_client_that_reconnected_in_the_window_stays_proven(tmp_path: Any) -> None:
    from thalovant._question import QuestionWait

    async def exercise() -> None:
        async with running() as hub:
            client = client_for(hub, tmp_path)
            try:
                await client.connect()
                older = QuestionWait(time.monotonic() + 30)
                await hub.go_away()
                await noticed(client)
                await hub.come_back()
                await client.connect()
                client._window_spent(older)
                assert client._link_proven
                client._window_spent(QuestionWait(time.monotonic() + 30))
                assert not client._link_proven
            finally:
                with suppress(ThalovantConnectionError):
                    await client.close()

    asyncio.run(exercise())
