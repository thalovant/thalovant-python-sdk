"""A question asked while the link to the hub is down, against a real socket.

The hub here is the in-process HiveMind hub of ``fake_hub.py``, stopped and
started again on the same port: the connection is really cut, and a redial is
really refused until the hub is back.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from fake_hub import FakeHub, Session, speak_back
from thalovant._question import LAST_LOOK_SECONDS, QuestionWait
from thalovant import (
    AsyncHubSession,
    AsyncThalovantClient,
    HubSession,
    ThalovantClient,
    ThalovantConnectionError,
    ThalovantTimeoutError,
)


class Hub(FakeHub):
    """A fake hub that records every question it is sent and can be taken away."""

    def __init__(self) -> None:
        super().__init__()
        self.questions: list[str] = []
        #: True: cut the connection as soon as a question has arrived, unanswered.
        self.cut_on_question = False
        self.responder = self._on_message

    def _on_message(self, session: Session, message: dict[str, Any]) -> Any:
        payload = message.get("payload") or {}
        if message.get("msg_type") != "bus" or payload.get("type") != "recognizer_loop:utterance":
            return None
        self.questions.append(payload["data"]["utterances"][0])
        if self.cut_on_question:
            return session.ws.close(code=1001)
        return speak_back(session, message)

    async def go_away(self) -> None:
        """Cut every connection and stop listening: a redial is refused."""
        server, self._server = self._server, None
        await self.drop_all(code=1001)
        assert server is not None
        await server.close()

    async def come_back(self) -> None:
        """Listen again, on the same port."""
        app = web.Application()
        app.router.add_get("/", self.handler)
        self._server = TestServer(app, host="127.0.0.1", port=self.port)
        await self._server.start_server()


@asynccontextmanager
async def running() -> AsyncIterator[Hub]:
    hub = Hub()
    await hub.start()
    try:
        yield hub
    finally:
        await hub.stop()


def client_for(hub: Hub, tmp_path: Any) -> AsyncThalovantClient:
    return AsyncThalovantClient(
        hub.identity(hub.register()), noise_state_dir=str(tmp_path / "noise"),
        reply_settle_seconds=0.05,
    )


async def noticed(client: AsyncThalovantClient) -> None:
    """Wait until the client has seen its link go."""
    stopped = client._link.stopped()
    assert stopped is not None
    await asyncio.wait_for(stopped.wait(), 5)


async def back_after(hub: Hub, seconds: float) -> None:
    await asyncio.sleep(seconds)
    await hub.come_back()


def test_a_question_asked_while_the_link_is_down_is_answered_when_it_is_back(tmp_path: Any) -> None:
    async def exercise() -> None:
        async with running() as hub:
            client = client_for(hub, tmp_path)
            try:
                assert (await client.ask("one", timeout=25)).text == "You said one"
                await hub.go_away()
                await noticed(client)
                back = asyncio.ensure_future(back_after(hub, 1.5))
                try:
                    reply = await client.ask("éteins la lumière de Zoé", timeout=12)
                finally:
                    await back
                assert reply.text == "You said éteins la lumière de Zoé"
                assert hub.questions == ["one", "éteins la lumière de Zoé"]
            finally:
                await client.close()

    asyncio.run(exercise())


def test_a_question_whose_link_dies_before_its_first_byte_is_sent_once(tmp_path: Any) -> None:
    async def exercise() -> None:
        async with running() as hub:
            client = client_for(hub, tmp_path)
            try:
                assert (await client.ask("one", timeout=25)).text == "You said one"
                transport = client._link.transport
                real = transport.emit_event

                async def cut_first(event_type: str, data: Any, context: Any) -> Any:
                    # The client has found its link ready; the socket goes now.
                    transport.emit_event = real
                    await transport._carrier.close_socket()
                    return await real(event_type, data, context)

                transport.emit_event = cut_first
                reply = await client.ask("two", timeout=12)
                assert reply.text == "You said two"
                assert hub.questions == ["one", "two"]
            finally:
                await client.close()

    asyncio.run(exercise())


def test_a_question_the_hub_received_is_never_sent_again(tmp_path: Any) -> None:
    async def exercise() -> None:
        async with running() as hub:
            client = client_for(hub, tmp_path)
            try:
                assert (await client.ask("one", timeout=25)).text == "You said one"
                hub.cut_on_question = True
                with pytest.raises((ThalovantConnectionError, ThalovantTimeoutError)):
                    await client.ask("set a timer", timeout=12)
                hub.cut_on_question = False
                await asyncio.sleep(2.5)  # longer than any pending redial
                assert hub.questions == ["one", "set a timer"]
            finally:
                await client.close()

    asyncio.run(exercise())


def test_a_link_that_stays_away_fails_in_the_window_and_nothing_goes_late(tmp_path: Any) -> None:
    async def exercise() -> None:
        async with running() as hub:
            client = client_for(hub, tmp_path)
            try:
                assert (await client.ask("one", timeout=25)).text == "You said one"
                await hub.go_away()
                await noticed(client)
                started = time.monotonic()
                with pytest.raises(ThalovantConnectionError):
                    await client.ask("too late", timeout=30)
                waited = time.monotonic() - started
                assert waited < 7.5
                await hub.come_back()
                await asyncio.sleep(2.5)
                assert hub.questions == ["one"]
            finally:
                await client.close()

    asyncio.run(exercise())


def test_after_one_window_has_run_out_the_next_question_fails_at_once(tmp_path: Any) -> None:
    async def exercise() -> None:
        async with running() as hub:
            client = client_for(hub, tmp_path)
            try:
                assert (await client.ask("one", timeout=25)).text == "You said one"
                await hub.go_away()
                await noticed(client)
                with pytest.raises(ThalovantConnectionError):
                    await client.ask("two", timeout=30)
                started = time.monotonic()
                with pytest.raises(ThalovantConnectionError):
                    await client.ask("three", timeout=30)
                assert time.monotonic() - started < 2
                # A link that comes up again earns the wait again.
                await hub.come_back()
                assert (await client.ask("four", timeout=25)).text == "You said four"
                await hub.go_away()
                await noticed(client)
                back = asyncio.ensure_future(back_after(hub, 1.5))
                try:
                    assert (await client.ask("five", timeout=12)).text == "You said five"
                finally:
                    await back
                assert hub.questions == ["one", "four", "five"]
            finally:
                await client.close()

    asyncio.run(exercise())


def test_a_hub_that_was_never_there_is_said_at_once(tmp_path: Any) -> None:
    async def exercise() -> None:
        async with running() as hub:
            client = client_for(hub, tmp_path)
            await hub.go_away()
            started = time.monotonic()
            try:
                with pytest.raises(ThalovantConnectionError):
                    await client.ask("anyone", timeout=30)
                assert time.monotonic() - started < 2
            finally:
                await client.close()

    asyncio.run(exercise())


def test_the_callers_timeout_ends_the_wait(tmp_path: Any) -> None:
    async def exercise() -> None:
        async with running() as hub:
            client = client_for(hub, tmp_path)
            try:
                assert (await client.ask("one", timeout=25)).text == "You said one"
                await hub.go_away()
                await noticed(client)
                started = time.monotonic()
                with pytest.raises((ThalovantConnectionError, ThalovantTimeoutError)):
                    await client.ask("short", timeout=1.0)
                assert time.monotonic() - started < 2
            finally:
                await client.close()

    asyncio.run(exercise())


def test_closing_the_client_ends_the_wait(tmp_path: Any) -> None:
    async def exercise() -> None:
        async with running() as hub:
            client = client_for(hub, tmp_path)
            assert (await client.ask("one", timeout=25)).text == "You said one"
            await hub.go_away()
            await noticed(client)
            asking = asyncio.ensure_future(client.ask("never mind", timeout=30))
            await asyncio.sleep(1.0)
            started = time.monotonic()
            await client.close()
            with pytest.raises((ThalovantConnectionError, ThalovantTimeoutError)):
                await asking
            assert time.monotonic() - started < 2
            await hub.come_back()
            await asyncio.sleep(2.5)
            assert hub.questions == ["one"]

    asyncio.run(exercise())


def test_an_async_session_waits_for_its_link_to_come_back(tmp_path: Any) -> None:
    async def exercise() -> None:
        async with running() as hub:
            identity = hub.identity(hub.register())

            async def connect() -> AsyncThalovantClient:
                client = AsyncThalovantClient(
                    identity, noise_state_dir=str(tmp_path / "noise"),
                    reply_settle_seconds=0.05, auto_reconnect=False,
                )
                try:
                    await client.connect()
                except BaseException:
                    await client.close()
                    raise
                return client

            session = AsyncHubSession(connect)
            try:
                assert (await session.ask("one", timeout=25)).text == "You said one"
                held = session.client
                await hub.go_away()
                await noticed(held)
                back = asyncio.ensure_future(back_after(hub, 1.5))
                try:
                    reply = await session.ask("two", timeout=12)
                finally:
                    await back
                assert reply.text == "You said two"
                assert hub.questions == ["one", "two"]
            finally:
                await session.close()

    asyncio.run(exercise())


def test_a_session_waits_for_its_link_to_come_back(tmp_path: Any) -> None:
    """The blocking `HubSession`, which is what the Mark II asks through."""

    async def exercise() -> None:
        async with running() as hub:
            identity = hub.identity(hub.register())

            def connect() -> ThalovantClient:
                client = ThalovantClient(
                    identity, noise_state_dir=str(tmp_path / "noise"),
                    reply_settle_seconds=0.05, auto_reconnect=False,
                )
                try:
                    client.connect()
                except BaseException:
                    client.close()
                    raise
                return client

            session = HubSession(connect, warm=False)
            try:
                assert (await asyncio.to_thread(session.ask, "one", timeout=25)).text == "You said one"
                await hub.go_away()
                await asyncio.sleep(0.5)
                back = asyncio.ensure_future(back_after(hub, 1.5))
                try:
                    reply = await asyncio.to_thread(session.ask, "two", timeout=12)
                finally:
                    await back
                assert reply.text == "You said two"
                assert hub.questions == ["one", "two"]
            finally:
                await asyncio.to_thread(session.close)

    asyncio.run(exercise())


def test_a_redial_that_hangs_does_not_outlast_the_questions_timeout() -> None:
    """A hub that accepts and says nothing: the factory blocks far longer than the caller waits."""
    release = threading.Event()
    calls: list[float] = []

    def connect() -> Any:
        calls.append(time.monotonic())
        if len(calls) == 1:
            raise ThalovantConnectionError("connection refused")
        release.wait(20)
        raise ThalovantConnectionError("handshake timed out")

    session = HubSession(connect, warm=False)
    session._link_proven = True
    started = time.monotonic()
    try:
        with pytest.raises((ThalovantConnectionError, ThalovantTimeoutError)):
            session.ask("turn off the lamp", timeout=1.5)
        assert time.monotonic() - started < 3.0
        assert len(calls) == 2
    finally:
        release.set()
        session.close()


def test_the_last_look_is_late_in_the_window() -> None:
    """A link back at 5.5 s of 6 is still used: the pauses do not stop at 5.25."""
    now = [100.0]
    wait = QuestionWait(deadline=1_000.0, clock=lambda: now[0])
    looks: list[float] = []
    while (pause := wait.next_pause()) is not None:
        now[0] += pause
        looks.append(now[0] - 100.0)
    assert looks[-1] == pytest.approx(6.0 - LAST_LOOK_SECONDS)
    assert all(look < 6.0 for look in looks)
