"""A redial that hangs holds up nobody else, against a real socket.

The connection to the in-process HiveMind hub of ``fake_hub.py`` is cut, and
the port is taken over by a listener that accepts and then says nothing: what a
half-dead tunnel does. The redial hangs there until the test lets go of it.
Questions asked meanwhile, and ``close()``, must not wait for it.
"""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from typing import Any

import pytest

from test_question_over_a_dropped_link import Hub
from thalovant import (
    AsyncHubSession,
    AsyncThalovantClient,
    HubSession,
    OriginPreference,
    ThalovantClient,
    ThalovantConnectionError,
    ThalovantTimeoutError,
)

#: How long a client would sit on the mute listener left to itself.
STALL_SECONDS = 40.0
FAILURES = (ThalovantConnectionError, ThalovantTimeoutError)


class Mute:
    """A listener that accepts connections and never says a word."""

    def __init__(self, port: int) -> None:
        self._server = socket.socket()
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        deadline = time.monotonic() + 5
        while True:
            try:
                self._server.bind(("127.0.0.1", port))
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        self._server.listen(8)
        self._server.settimeout(0.05)
        self._held: list[socket.socket] = []
        self.dialled = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                connection, _ = self._server.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            self._held.append(connection)
            self.dialled.set()

    def close(self) -> None:
        """Stop listening and cut every connection held."""
        self._stop.set()
        self._thread.join(2)
        self._server.close()
        for connection in self._held:
            with suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)
            connection.close()
        self._held.clear()


class HubThread:
    """The fake hub on an event loop of its own, for blocking code to talk to."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self._thread.start()
        self.hub = Hub()
        self.run(self.hub.start())
        self.port = self.hub.port
        self.mute: Mute | None = None
        self._closed = False

    def run(self, coroutine: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(15)

    def cut_to_silence(self) -> Mute:
        """Cut the connection; whoever dials next is accepted and then ignored."""
        self.run(self.hub.go_away())
        self.mute = Mute(self.port)
        return self.mute

    def come_back(self) -> None:
        if self.mute is not None:
            self.mute.close()
            self.mute = None
        self.run(self.hub.come_back())

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.mute is not None:
            self.mute.close()
        with suppress(Exception):
            self.run(self.hub.stop())
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(5)
        if not self._thread.is_alive():
            self.loop.close()


@contextmanager
def hub_thread() -> Iterator[HubThread]:
    hub = HubThread()
    try:
        yield hub
    finally:
        hub.close()


def factory(hub: HubThread, tmp_path: Any) -> Callable[[], ThalovantClient]:
    identity = hub.hub.identity(hub.hub.register())

    def connect() -> ThalovantClient:
        client = ThalovantClient(
            identity, noise_state_dir=str(tmp_path / "noise"), reply_settle_seconds=0.05,
            auto_reconnect=False, connect_timeout=STALL_SECONDS, handshake_timeout=STALL_SECONDS,
        )
        try:
            client.connect(timeout=STALL_SECONDS)
        except BaseException:
            with suppress(Exception):
                client.close(timeout=1)
            raise
        return client

    return connect


def timed(call: Callable[[], Any], limit: float) -> tuple[float, BaseException | None]:
    """Run *call* on a thread; fail the test if it is not over within *limit* seconds."""
    outcome: list[BaseException | None] = []

    def run() -> None:
        try:
            call()
        except BaseException as error:
            outcome.append(error)
        else:
            outcome.append(None)

    thread = threading.Thread(target=run, daemon=True)
    started = time.monotonic()
    thread.start()
    thread.join(limit)
    assert not thread.is_alive(), f"still blocked after {limit:g}s"
    return time.monotonic() - started, outcome[0]


def test_a_question_behind_a_hanging_redial_keeps_its_own_timeout(tmp_path: Any) -> None:
    with hub_thread() as hub:
        session = HubSession(factory(hub, tmp_path), warm=False)
        try:
            assert session.ask("one", timeout=25).text == "You said one"
            mute = hub.cut_to_silence()
            time.sleep(0.5)
            _, first = timed(lambda: session.ask("two", timeout=4), 9)
            assert isinstance(first, FAILURES)
            assert mute.dialled.is_set()
            assert session._dialing is not None  # the redial that question started is still hanging
            waited, second = timed(lambda: session.ask("allume chez Zoé", timeout=2), 5)
            assert isinstance(second, FAILURES)
            assert waited < 3.5
            assert hub.hub.questions == ["one"]
        finally:
            hub.close()
            session.close()


def test_close_does_not_wait_for_a_hanging_redial(tmp_path: Any) -> None:
    with hub_thread() as hub:
        session = HubSession(factory(hub, tmp_path), warm=False)
        try:
            assert session.ask("one", timeout=25).text == "You said one"
            hub.cut_to_silence()
            time.sleep(0.5)
            _, first = timed(lambda: session.ask("two", timeout=4), 9)
            assert isinstance(first, FAILURES)
            assert session._dialing is not None  # still dialling the silent listener
            waited, error = timed(session.close, 4)
            assert error is None
            assert waited < 2
        finally:
            hub.close()
            session.close()


def test_close_releases_the_question_that_is_waiting_for_the_redial(tmp_path: Any) -> None:
    with hub_thread() as hub:
        session = HubSession(factory(hub, tmp_path), warm=False)
        asked: list[BaseException] = []
        try:
            assert session.ask("one", timeout=25).text == "You said one"
            mute = hub.cut_to_silence()
            time.sleep(0.5)

            def ask() -> None:
                try:
                    session.ask("never mind", timeout=30)
                except BaseException as error:
                    asked.append(error)

            asking = threading.Thread(target=ask, daemon=True)
            asking.start()
            assert mute.dialled.wait(5)
            waited, error = timed(session.close, 4)
            assert error is None
            assert waited < 2
            asking.join(2)
            assert not asking.is_alive()
            assert asked and isinstance(asked[0], FAILURES)
            assert hub.hub.questions == ["one"]
        finally:
            hub.close()
            session.close()


def test_a_redial_started_by_the_probe_holds_up_neither_a_question_nor_close(tmp_path: Any) -> None:
    with hub_thread() as hub:
        session = HubSession(factory(hub, tmp_path), warm=False)
        try:
            assert session.ask("one", timeout=25).text == "You said one"
            mute = hub.cut_to_silence()
            time.sleep(0.5)
            session.probe()
            assert mute.dialled.wait(5)
            waited, error = timed(lambda: session.ask("two", timeout=2), 5)
            assert isinstance(error, FAILURES)
            assert waited < 3.5
            waited, error = timed(session.close, 4)
            assert error is None
            assert waited < 2
            assert hub.hub.questions == ["one"]
        finally:
            hub.close()
            session.close()


def test_an_event_waiting_for_a_hanging_redial_does_not_hold_up_a_question(tmp_path: Any) -> None:
    with hub_thread() as hub:
        session = HubSession(factory(hub, tmp_path), warm=False)
        try:
            assert session.ask("one", timeout=25).text == "You said one"
            mute = hub.cut_to_silence()
            time.sleep(0.5)

            def emit() -> None:
                with suppress(Exception):
                    session.emit("test.event", {})

            threading.Thread(target=emit, daemon=True).start()
            assert mute.dialled.wait(5)
            waited, error = timed(lambda: session.ask("two", timeout=2), 5)
            assert isinstance(error, FAILURES)
            assert waited < 3.5
        finally:
            hub.close()
            session.close()


def test_the_session_answers_again_once_the_hanging_redial_has_ended(tmp_path: Any) -> None:
    with hub_thread() as hub:
        session = HubSession(factory(hub, tmp_path), warm=False)
        try:
            assert session.ask("one", timeout=25).text == "You said one"
            hub.cut_to_silence()
            time.sleep(0.5)
            _, first = timed(lambda: session.ask("two", timeout=4), 9)
            assert isinstance(first, FAILURES)
            hub.come_back()
            deadline = time.monotonic() + 20
            while True:
                try:
                    assert session.ask("three", timeout=8).text == "You said three"
                    break
                except FAILURES:
                    assert time.monotonic() < deadline, "the session never came back"
                    time.sleep(0.2)
            assert hub.hub.questions == ["one", "three"]
        finally:
            hub.close()
            session.close()


def test_a_client_whose_dial_ends_after_close_is_closed() -> None:
    dialling, release, closed = threading.Event(), threading.Event(), threading.Event()

    class Late:
        def close(self) -> None:
            closed.set()

    def connect() -> Any:
        dialling.set()
        release.wait(10)
        return Late()

    session = HubSession(connect, warm=False)
    session.warm()
    assert dialling.wait(5)
    waited, error = timed(session.close, 4)
    assert error is None and waited < 2
    release.set()
    assert closed.wait(5)
    assert not session.held


def test_one_dial_at_a_time() -> None:
    dialling, release = threading.Event(), threading.Event()
    calls: list[int] = []

    def connect() -> Any:
        calls.append(1)
        dialling.set()
        release.wait(10)
        raise ThalovantConnectionError("handshake timed out")

    session = HubSession(connect, warm=False)
    try:
        session.warm()
        assert dialling.wait(5)
        for _ in range(3):
            session.warm()
            session.probe()
            _, error = timed(lambda: session.ask("two", timeout=0.3), 3)
            assert isinstance(error, FAILURES)
        assert len(calls) == 1
    finally:
        release.set()
        session.close()


def test_closing_an_origin_preference_does_not_wait_for_its_dial() -> None:
    dialling, release = threading.Event(), threading.Event()

    class Hanging:
        def connect(self, timeout: float) -> None:
            dialling.set()
            release.wait(10)

        def close(self) -> None:
            pass

    origin = OriginPreference("")
    dial = threading.Thread(
        target=lambda: origin.connect(lambda _: Hanging(), host="", connect_timeout=1), daemon=True,
    )
    dial.start()
    try:
        assert dialling.wait(5)
        waited, error = timed(origin.close, 4)
        assert error is None and waited < 2
    finally:
        release.set()
        dial.join(5)


# -- the asyncio twin ---------------------------------------------------------


def async_factory(hub: Hub, tmp_path: Any) -> Any:
    identity = hub.identity(hub.register())

    async def connect() -> AsyncThalovantClient:
        client = AsyncThalovantClient(
            identity, noise_state_dir=str(tmp_path / "noise"), reply_settle_seconds=0.05,
            auto_reconnect=False, connect_timeout=STALL_SECONDS, handshake_timeout=STALL_SECONDS,
        )
        try:
            await client.connect(timeout=STALL_SECONDS)
        except BaseException:
            with suppress(Exception):
                await client.close(timeout=1)
            raise
        return client

    return connect


async def dialled(mute: Mute) -> None:
    deadline = time.monotonic() + 5
    while not mute.dialled.is_set():
        assert time.monotonic() < deadline, "nobody dialled"
        await asyncio.sleep(0.05)


@pytest.mark.parametrize("what", ["question", "close"])
def test_an_async_redial_that_hangs_holds_up_neither_a_question_nor_close(
    tmp_path: Any, what: str,
) -> None:
    async def exercise() -> None:
        hub = Hub()
        await hub.start()
        session = AsyncHubSession(async_factory(hub, tmp_path))
        mute: Mute | None = None
        keeping: asyncio.Future[Any] | None = None
        try:
            assert (await session.ask("one", timeout=25)).text == "You said one"
            port = hub.port
            await hub.go_away()
            mute = Mute(port)
            keeping = asyncio.ensure_future(session.run())
            await dialled(mute)
            started = time.monotonic()
            if what == "question":
                call = asyncio.ensure_future(session.ask("deux, Zoé", timeout=2))
            else:
                call = asyncio.ensure_future(session.close())
            finished, _ = await asyncio.wait({call}, timeout=5)
            waited = time.monotonic() - started
            if not finished:
                call.cancel()
            assert finished, "still blocked after 5s"
            if what == "question":
                assert isinstance(call.exception(), FAILURES)
                assert waited < 3.5
            else:
                call.result()
                assert waited < 2
                # ...and the loop that was keeping the link has ended with it.
                done, _ = await asyncio.wait({keeping}, timeout=3)
                assert done
                keeping.result()
            assert hub.questions == ["one"]
        finally:
            if mute is not None:
                mute.close()
            if keeping is not None:
                keeping.cancel()
                with suppress(BaseException):
                    await keeping
            with suppress(Exception):
                await asyncio.wait_for(session.close(), 10)
            with suppress(Exception):
                await hub.stop()

    asyncio.run(exercise())


# -- what a question has left, and who is released by close() -----------------


class Quiet:
    """A client that answers and says what it was asked with."""

    def __init__(self) -> None:
        self.asked: list[dict[str, Any]] = []
        self.closed = 0

    def connection_info(self) -> Any:
        return type("Info", (), {"phase": "ready"})()

    def on(self, *_: Any) -> None:
        pass

    def close(self) -> None:
        self.closed += 1

    def ask(self, text: str, **kwargs: Any) -> str:
        self.asked.append(kwargs)
        return "ok"


def test_a_question_has_only_what_the_dial_left_of_its_timeout() -> None:
    client = Quiet()

    def slow() -> Quiet:
        time.sleep(0.8)
        return client

    session = HubSession(slow, warm=False)
    try:
        assert session.ask("hi", timeout=1.5) == "ok"
        assert client.asked[0]["timeout"] < 0.8
        # and a dial that outlasts it is the question's failure, not a late send
        slower = Quiet()
        late = HubSession(lambda: (time.sleep(1.2), slower)[1], warm=False)
        try:
            with pytest.raises(FAILURES):
                late.ask("hi", timeout=1.0)
            assert slower.asked == []
        finally:
            late.close()
    finally:
        session.close()


def test_close_does_not_wait_for_a_retirement_the_dial_is_making() -> None:
    retiring, release = threading.Event(), threading.Event()

    class Stuck:
        def close(self) -> None:
            retiring.set()
            release.wait(10)

    session = HubSession(lambda: Quiet(), warm=False)
    session._retired = Stuck()
    try:
        session.warm()
        assert retiring.wait(5)
        waited, error = timed(session.close, 4)
        assert error is None and waited < 2
    finally:
        release.set()
        session.close()


def test_an_origin_retries_a_retirement_that_close_asked_for_during_a_dial() -> None:
    dialling, release = threading.Event(), threading.Event()
    closes: list[int] = []

    class Failing:
        def connect(self, timeout: float) -> None:
            dialling.set()
            release.wait(10)
            raise ThalovantConnectionError("handshake timed out")

        def close(self) -> None:
            closes.append(1)
            if len(closes) == 1:
                raise OSError("close refused")

    origin = OriginPreference("")
    outcome: list[BaseException] = []

    def dial() -> None:
        try:
            origin.connect(lambda _: Failing(), host="", connect_timeout=1)
        except BaseException as error:
            outcome.append(error)

    thread = threading.Thread(target=dial, daemon=True)
    thread.start()
    assert dialling.wait(5)
    waited, error = timed(origin.close, 4)
    assert error is None and waited < 2
    release.set()
    thread.join(5)
    assert not thread.is_alive()
    assert len(closes) == 2 and origin._retired is None


def test_async_waiters_are_released_by_close_even_if_the_factory_is_slow_to_give_up() -> None:
    async def exercise() -> None:
        async def stubborn() -> Any:
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                await asyncio.sleep(3)  # cleanup that takes its time
                raise
            return Quiet()

        session = AsyncHubSession(stubborn)
        waiting = asyncio.ensure_future(session.connect())
        await asyncio.sleep(0.2)
        started = time.monotonic()
        await session.close()
        with suppress(ThalovantConnectionError):
            await asyncio.wait_for(waiting, 2)
        assert waiting.done()
        assert isinstance(waiting.exception(), ThalovantConnectionError)
        assert time.monotonic() - started < 2

    asyncio.run(exercise())


def test_an_async_client_is_closed_through_a_second_cancellation() -> None:
    async def exercise() -> None:
        finished = asyncio.Event()

        class Slow:
            async def close(self) -> None:
                await asyncio.sleep(0.3)
                finished.set()

        async def never() -> Any:
            raise AssertionError("not dialled")

        session = AsyncHubSession(never)
        retiring = asyncio.ensure_future(session._retire(Slow()))
        await asyncio.sleep(0.05)
        retiring.cancel()
        with suppress(asyncio.CancelledError):
            await retiring
        await asyncio.wait_for(finished.wait(), 2)

    asyncio.run(exercise())
