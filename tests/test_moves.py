"""AsyncHubSession.run follows a sleep and a new network instead of waiting for the ping."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from thalovant import AsyncHubSession, HubSessionPolicy, ThalovantConnectionError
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

    def connection_info(self):
        return SimpleNamespace(phase=self.phase)

    async def ask(self, _text, **_kwargs):
        await self.answer.wait()
        return "answered"

    async def reply(self, *_args):
        return "replied"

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
        await asyncio.sleep(LOOK * 5)
        # What the hub asks meanwhile can be part of the answer.
        assert await asyncio.wait_for(session.reply(None, "ask.response"), 1) == "replied"
        waiting.set()
        client.answer.set()
        assert len(built) == 1 and session.connected
        assert await first == await second == "answered"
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


def test_another_address_is_a_move_and_is_told_once():
    async def moved(moves):
        try:
            await asyncio.wait_for(moves.moved(), LOOK * 5)
        except asyncio.TimeoutError:
            return False
        return True

    async def exercise():
        computer = Computer()
        moves = computer.moves()
        assert not await moved(moves)
        # Between two calls, too: run() does not listen while it dials.
        computer.address = "198.51.100.7"
        assert await moved(moves)
        assert not await moved(moves)
        computer.address = None
        moves.settle()
        assert not await moved(moves)
        assert not moves.slept_meanwhile()

    asyncio.run(exercise())


def test_looking_up_the_way_out_never_fails(monkeypatch):
    own_addresses()  # whatever they are here; two lookups can differ

    def none_left(*_args, **_kwargs):
        raise OSError("no socket")

    monkeypatch.setattr("thalovant._moves.socket.socket", none_left)
    assert own_addresses() == (None, None)
