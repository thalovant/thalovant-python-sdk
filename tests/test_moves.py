"""AsyncHubSession.run follows a sleep and a new network instead of waiting for the ping."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from thalovant import AsyncHubSession, HubSessionPolicy, ThalovantConnectionError, ThalovantHubKeyChangedError
from thalovant._moves import Moves, own_addresses
from thalovant.session import LinkSupervisor

LOOK = 0.02
#: No probe and no second step of the ladder within a test: only a move explains a new link.
SLOW = HubSessionPolicy(retry_seconds=30, retry_ceiling_seconds=120, probe_seconds=60)


class Computer:
    """One that moves, and sleeps, when the test says so."""

    def __init__(self) -> None:
        self.address: str | None = None
        self.wall = 0.0

    def moves(self, look_seconds: float = LOOK) -> Moves:
        return Moves(lambda: (self.address, None), lambda: self.wall, look_seconds)


class Client:
    def __init__(self) -> None:
        self.phase = "ready"
        self.answer = asyncio.Event()
        self.handlers: dict[str, list] = {}

    def connection_info(self):
        return SimpleNamespace(phase=self.phase)

    async def ask(self, _text, **_kwargs):
        await self.answer.wait()
        return "answered"

    async def reply(self, *_args):
        return "replied"

    async def emit(self, *_args):
        await self.answer.wait()

    def on(self, name, handler):
        self.handlers.setdefault(name, []).append(handler)

        def off():
            self.handlers[name].remove(handler)
            if not self.handlers[name]:
                del self.handlers[name]

        return off

    async def close(self):
        self.phase = "closed"


def _building(policy=SLOW, fails=lambda: False):
    built: list[Client] = []
    tries: list[float] = []

    async def connect():
        tries.append(asyncio.get_running_loop().time())
        if fails():
            raise ThalovantConnectionError("no way out")
        built.append(Client())
        return built[-1]

    return AsyncHubSession(connect, policy=policy, settle_seconds=0), built, tries


async def _eventually(predicate, timeout=5.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        assert loop.time() < deadline, "condition never became true"
        await asyncio.sleep(0.005)


async def _ended(session, running):
    await session.close()
    await asyncio.wait_for(running, 2)


def test_a_link_the_computer_moved_away_from_is_replaced_once():
    async def exercise():
        computer = Computer()
        session, built, _ = _building()
        states: list[bool] = []
        session.on_state_change(states.append)
        running = asyncio.ensure_future(session._run_watching(computer.moves()))
        await _eventually(lambda: session.connected)
        await asyncio.sleep(LOOK * 5)
        assert len(built) == 1

        computer.address = "198.51.100.7"
        await _eventually(lambda: len(built) == 2 and session.connected)
        assert built[0].phase == "closed"
        await asyncio.sleep(LOOK * 10)
        assert len(built) == 2
        assert states == [True, False, True]
        await _ended(session, running)

    asyncio.run(exercise())


def test_a_sleep_the_probe_wakes_from_first_is_still_seen():
    """After a sleep every timer is due at once: the first one must not hide the others."""

    async def exercise():
        computer = Computer()
        session, built, _ = _building(HubSessionPolicy(probe_seconds=0.1))
        # The look would end long after the probe.
        running = asyncio.ensure_future(session._run_watching(computer.moves(look_seconds=30)))
        await _eventually(lambda: session.connected)
        await asyncio.sleep(0.02)
        computer.wall += 3600
        await _eventually(lambda: len(built) == 2 and session.connected)
        await asyncio.sleep(0.3)
        assert len(built) == 2
        await _ended(session, running)

    asyncio.run(exercise())


def test_a_link_is_not_taken_from_under_any_question_but_replies_go_out():
    async def exercise():
        computer = Computer()
        session, built, _ = _building()
        running = asyncio.ensure_future(session._run_watching(computer.moves()))
        await _eventually(lambda: session.connected)
        first = asyncio.ensure_future(session.ask("one", timeout=30))
        await asyncio.sleep(0)
        client = built[0]
        waiting, client.answer = client.answer, asyncio.Event()
        await asyncio.sleep(0.01)
        second = asyncio.ensure_future(session.ask("two", timeout=30))
        await asyncio.sleep(0.01)

        computer.address = "198.51.100.7"
        await _eventually(lambda: session._left_behind)
        await asyncio.sleep(LOOK * 5)  # run() has been woken, and more than once
        # What the hub asks meanwhile can be part of the answer.
        assert await asyncio.wait_for(session.reply(None, "ask.response"), 1) == "replied"
        waiting.set()
        client.answer.set()
        assert len(built) == 1 and session.connected
        assert await first == await second == "answered"
        await _eventually(lambda: len(built) == 2 and session.connected)
        await _ended(session, running)

    asyncio.run(exercise())


def test_a_link_is_not_taken_from_under_an_emit():
    async def exercise():
        computer = Computer()
        session, built, _ = _building()
        running = asyncio.ensure_future(session._run_watching(computer.moves()))
        await _eventually(lambda: session.connected)
        sending = asyncio.ensure_future(session.emit("speak"))
        await asyncio.sleep(0.01)
        computer.address = "198.51.100.7"
        await _eventually(lambda: session._left_behind)
        await asyncio.sleep(LOOK * 5)
        assert len(built) == 1 and built[0].phase == "ready" and not sending.done()
        built[0].answer.set()
        await sending
        await _eventually(lambda: len(built) == 2 and session.connected)
        await _ended(session, running)

    asyncio.run(exercise())


def test_a_new_network_is_tried_at_once():
    async def exercise():
        computer = Computer()
        session, built, tries = _building(fails=lambda: computer.address is None)
        running = asyncio.ensure_future(session._run_watching(computer.moves()))
        await _eventually(lambda: len(tries) == 1)
        await asyncio.sleep(LOOK * 5)
        assert len(tries) == 1  # the ladder's first step is 30 s

        computer.address = "198.51.100.7"
        await _eventually(lambda: session.connected)
        assert len(tries) == 2 and len(built) == 1
        await _ended(session, running)

    asyncio.run(exercise())


def test_a_move_starts_the_ladder_afresh_and_leaves_the_refusal_clock():
    supervisor = LinkSupervisor()
    assert [supervisor.after("refused", now).wait_seconds for now in (0, 10, 30)] == [10, 20, 40]
    supervisor.moved()
    assert supervisor.after("refused", 70).wait_seconds == 10
    assert supervisor.after("refused", 600).action == "give_up"


def test_a_move_is_told_once():
    computer = Computer()
    moves = computer.moves()
    assert not moves.moved()
    computer.address = "198.51.100.7"
    assert moves.moved()
    assert not moves.moved()
    computer.wall += 19
    assert not moves.moved()
    computer.wall += 21
    assert moves.moved()
    computer.wall -= 3600  # a clock put back is not a sleep
    assert not moves.moved()


def test_a_sleep_while_dialling_is_seen_and_a_slow_dial_is_not_one():
    async def exercise(sleeps):
        computer = Computer()
        gates = [asyncio.Event(), asyncio.Event()]
        built: list[Client] = []

        async def connect():
            await gates[len(built)].wait()
            built.append(Client())
            return built[-1]

        gates[1].set()
        session = AsyncHubSession(connect, policy=SLOW, settle_seconds=0)
        running = asyncio.ensure_future(session._run_watching(computer.moves()))
        await asyncio.sleep(LOOK * 3)
        for _ in range(1 if sleeps else 6):  # 36 s in all, looked at along the way
            computer.wall += 3600 if sleeps else 6
            seen = session._moves._looked_at
            await _eventually(lambda seen=seen: session._moves._looked_at > seen)
        gates[0].set()
        await _eventually(lambda: len(built) == (2 if sleeps else 1) and session.connected)
        await asyncio.sleep(LOOK * 5)
        assert len(built) == (2 if sleeps else 1)
        await _ended(session, running)

    asyncio.run(exercise(True))
    asyncio.run(exercise(False))


def test_a_dial_that_fails_after_a_move_is_tried_again_at_once():
    async def exercise():
        computer = Computer()
        gate = asyncio.Event()
        tries = 0

        async def connect():
            nonlocal tries
            tries += 1
            if tries == 1:
                await gate.wait()
                raise ThalovantConnectionError("the network it began on is gone")
            return Client()

        session = AsyncHubSession(connect, policy=SLOW, settle_seconds=0)
        running = asyncio.ensure_future(session._run_watching(computer.moves()))
        await _eventually(lambda: tries == 1)
        computer.address = "198.51.100.7"
        await _eventually(lambda: session._left_behind)
        gate.set()
        await _eventually(lambda: session.connected)  # the ladder's first step is 30 s
        assert tries == 2
        await _ended(session, running)

    asyncio.run(exercise())


def test_a_dial_that_ends_the_session_ends_it_after_a_move_too():
    async def exercise():
        computer = Computer()
        gate = asyncio.Event()
        tries = 0

        async def connect():
            nonlocal tries
            tries += 1
            await gate.wait()
            raise ThalovantHubKeyChangedError("another key")

        session = AsyncHubSession(connect, policy=SLOW, settle_seconds=0)
        running = asyncio.ensure_future(session._run_watching(computer.moves()))
        await _eventually(lambda: tries == 1)
        computer.address = "198.51.100.7"
        await _eventually(lambda: session._left_behind)
        gate.set()
        with pytest.raises(ThalovantHubKeyChangedError):
            await asyncio.wait_for(running, 2)
        assert tries == 1
        await session.close()

    asyncio.run(exercise())


def test_a_link_another_call_brought_up_is_followed_too():
    """run() can be waiting on the link before it: a client of one's own may not say that it stopped."""

    async def exercise():
        computer = Computer()
        session, built, _ = _building()
        running = asyncio.ensure_future(session._run_watching(computer.moves()))
        await _eventually(lambda: session.connected)
        # The call is the first to notice the new network: its link is not one left behind.
        computer.address = "203.0.113.9"
        built[0].phase = "closed"
        await session.reply(None, "ask.response")
        assert len(built) == 2
        await asyncio.sleep(LOOK * 5)
        assert len(built) == 2

        computer.address = "198.51.100.7"
        await _eventually(lambda: len(built) == 3 and session.connected)
        assert built[1].phase == "closed"
        await _ended(session, running)

    asyncio.run(exercise())


def test_an_old_link_that_never_closes_does_not_hold_up_the_new_one(monkeypatch):
    monkeypatch.setattr("thalovant.session._LEFT_CLOSE_SECONDS", 0.05)

    async def exercise():
        computer = Computer()
        session, built, _ = _building()
        running = asyncio.ensure_future(session._run_watching(computer.moves()))
        await _eventually(lambda: session.connected)
        given_up: list[bool] = []

        async def never():
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                given_up.append(True)
                raise

        built[0].close = never
        computer.address = "198.51.100.7"
        await _eventually(lambda: len(built) == 2 and session.connected, timeout=2)
        assert session._leaving and not given_up
        await _ended(session, running)
        assert given_up == [True] and not session._leaving

    asyncio.run(exercise())


def test_a_handler_taken_off_while_the_old_link_closes_hears_no_more_from_it():
    async def exercise():
        computer = Computer()
        session, built, _ = _building()
        heard: list[str] = []
        off = session.on("speak", heard.append)
        running = asyncio.ensure_future(session._run_watching(computer.moves()))
        await _eventually(lambda: session.connected)
        closed = asyncio.Event()
        old, old.close = built[0], closed.wait
        computer.address = "198.51.100.7"
        await _eventually(lambda: len(built) == 2 and session.connected)
        assert session._leaving
        assert old.handlers == built[1].handlers == {"speak": [heard.append]}

        off()
        assert old.handlers == built[1].handlers == {}
        closed.set()
        await _eventually(lambda: not session._leaving)
        assert not session._bound
        await _ended(session, running)

    asyncio.run(exercise())


def test_an_old_link_that_fails_to_close_is_closed_again():
    async def exercise():
        computer = Computer()
        session, built, _ = _building()
        running = asyncio.ensure_future(session._run_watching(computer.moves()))
        await _eventually(lambda: session.connected)
        closes = 0

        async def close():
            nonlocal closes
            closes += 1
            if closes == 1:
                raise ThalovantConnectionError("not in time")

        built[0].close = close
        computer.address = "198.51.100.7"
        await _eventually(lambda: len(built) == 2 and session.connected)
        await _ended(session, running)
        assert closes == 2

    asyncio.run(exercise())


def test_a_reply_that_fails_leaves_the_link_to_the_question_on_it():
    async def exercise():
        session, built, _ = _building()
        await session.connect()
        question = asyncio.ensure_future(session.ask("one", timeout=30))
        await asyncio.sleep(0.01)

        async def refused(*_args):
            raise ValueError("no such type")

        built[0].reply = refused
        with pytest.raises(ValueError):
            await session.reply(None, "")
        assert session.connected and built[0].phase == "ready"
        built[0].answer.set()
        assert await question == "answered"
        with pytest.raises(ValueError):
            await session.reply(None, "")
        assert not session.held
        await session.close()

    asyncio.run(exercise())


def test_a_subscription_made_while_a_link_settles_reaches_it():
    async def exercise():
        early: list[str] = []
        heard: list[str] = []

        class Settling(Client):
            def __init__(self):
                super().__init__()
                self._link = SimpleNamespace(stopped=lambda: self.stop, connection_info=self.connection_info)
                self.stop = asyncio.Event()

        client = Settling()

        async def connect():
            return client

        session = AsyncHubSession(connect, policy=SLOW, settle_seconds=0.1)
        session.on("before", early.append)
        dial = asyncio.ensure_future(session.connect())
        await _eventually(lambda: "before" in client.handlers)
        assert not session.held
        session.on("during", heard.append)
        gone = session.on("gone", heard.append)
        gone()
        await dial
        assert session.connected
        assert client.handlers == {"before": [early.append], "during": [heard.append]}
        client.handlers["during"][0]("a word")
        assert heard == ["a word"] and not early
        await session.close()

    asyncio.run(exercise())


def test_looking_up_the_way_out_never_fails(monkeypatch):
    own_addresses()  # whatever they are here; two lookups can differ

    def none_left(*_args, **_kwargs):
        raise OSError("no socket")

    monkeypatch.setattr("thalovant._moves.socket.socket", none_left)
    assert own_addresses() == (None, None)
