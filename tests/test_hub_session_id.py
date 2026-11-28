"""A lasting hub session id: the name a hub files a connection under, so what it says later --
a reminder -- still arrives after a reconnect."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

import thalovant._hive as hive_module
import thalovant.client as client_module
from fake_hub import HubThread, speak_back
from thalovant import HubSession, ThalovantClient

NAME = "kitchen-speaker-0123456789abcdef"
HOLD = 0.6
QUIET = 0.2


@pytest.fixture
def hub():
    running = HubThread()
    running.hub.responder = speak_back
    yield running
    running.close()


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(hive_module, "HUB_LETS_GO_SECONDS", HOLD)
    monkeypatch.setattr(hive_module, "RECLAIM_QUIET_SECONDS", QUIET)
    monkeypatch.setattr(hive_module, "_UNCONFIRMED_ENDS", {})
    monkeypatch.setattr(client_module, "_REDIAL_FIRST_SECONDS", 0.05)
    monkeypatch.setattr(client_module, "_RECLAIM_RECHECK_SECONDS", 0.05)


def _client(hub, tmp_path, record=None, **kwargs):
    record = record or hub.hub.register()
    return ThalovantClient(hub.hub.identity(record), noise_state_dir=str(tmp_path / "noise"),
                           reply_settle_seconds=0.05, **kwargs)


def _until(check, why, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, why
        time.sleep(0.01)


def _lose(hub, session):
    """The link ends with no close frame, as a network that went away ends it."""

    async def abort():
        session.ws._req.transport.abort()

    hub.call(abort)


def _declared(session):
    return session.hello["session"]["session_id"]


def test_each_connection_has_a_new_session_id_unless_one_is_given(hub, tmp_path):
    client = _client(hub, tmp_path)
    try:
        client.connect()
        first = _declared(hub.session())
        client.close()
        client.connect()
        second = _declared(hub.session())
        assert first != second
        assert client._core._link.transport.reclaim_in() is None
    finally:
        client.close()


def test_the_given_session_id_is_every_connections_name(hub, tmp_path):
    record = hub.hub.register()
    client = _client(hub, tmp_path, record, hub_session_id=NAME)
    try:
        client.connect()
        first = hub.session()
        assert _declared(first) == NAME
        _lose(hub, first)
        assert _declared(hub.session()) == NAME  # the redial
        client.close()
    finally:
        client.close()
    rebuilt = _client(hub, tmp_path, record, hub_session_id=NAME)
    try:
        rebuilt.connect()
        assert _declared(hub.session()) == NAME
        # A message that names no session of its own is filed under it too.
        rebuilt.emit("thalovant.test", {})
        session = hub.hub.sessions[-1]

        async def received():
            message = await asyncio.wait_for(session.received.get(), 5)
            return message["payload"]["context"]["session"]["session_id"]

        assert hub.call(received) == NAME
    finally:
        rebuilt.close()


def test_a_lost_link_is_dialled_once_more_after_the_hub_has_let_go(hub, tmp_path):
    client = _client(hub, tmp_path, hub_session_id=NAME)
    heard: list[str] = []
    try:
        client.connect()
        client.on("speak", lambda event: heard.append(event.data["utterance"]))
        first = hub.session()
        lost = time.monotonic()
        _lose(hub, first)
        second = hub.session()  # at once, while the hub may still hold the first
        assert time.monotonic() - lost < HOLD
        third = hub.session()  # once more, after it cannot
        assert time.monotonic() - lost >= HOLD
        assert _declared(second) == _declared(third) == NAME
        _until(client._core._link.transport.is_connected, "not back")
        # Subscriptions came along, and that is the end of it.
        hub.call(third.send_bus, "speak", {"utterance": "Water the plants."})
        _until(lambda: heard == ["Water the plants."], "the reminder was not heard")
        time.sleep(HOLD * 2)
        assert hub.hub.attempts == 3
    finally:
        client.close()


@pytest.mark.parametrize("code", [None, 1001])
def test_a_link_the_hub_closed_is_not_dialled_twice(hub, tmp_path, code):
    client = _client(hub, tmp_path, hub_session_id=NAME)
    try:
        client.connect()
        hub.session()
        hub.call(lambda: hub.hub.drop_all(code=code))
        hub.session()
        time.sleep(HOLD * 2)
        assert hub.hub.attempts == 2
    finally:
        client.close()


def test_a_long_outage_leaves_nothing_to_take_back(hub, tmp_path, monkeypatch):
    monkeypatch.setattr(client_module, "_REDIAL_FIRST_SECONDS", HOLD * 4)
    client = _client(hub, tmp_path, hub_session_id=NAME)
    try:
        client.connect()
        _lose(hub, hub.session())
        hub.session(timeout=20)
        time.sleep(HOLD * 2)
        assert hub.hub.attempts == 2
    finally:
        client.close()


def test_a_rebuilt_client_takes_the_name_back_too(hub, tmp_path):
    """HubSession throws a broken client away; the new one connects under the same name."""
    record = hub.hub.register()

    def connect():
        client = _client(hub, tmp_path, record, hub_session_id=NAME, auto_reconnect=True)
        client.connect()
        return client

    session = HubSession(connect, warm=False)
    try:
        session.emit("thalovant.test", {})
        first = hub.session()
        held = session._client
        held.close()  # given up on by the speaker, which says nothing of the hub
        session.probe()
        hub.session()
        hub.session()  # the new client dials again once the first is surely gone
        assert hub.hub.attempts == 3
        assert first is not None
    finally:
        session.close()


def _lost_then_back(hub, tmp_path, **kwargs):
    """A client on the connection it dialled after losing one: the one that may be renamed."""
    client = _client(hub, tmp_path, hub_session_id=NAME, **kwargs)
    client.connect()
    _lose(hub, hub.session())
    return client, hub.session()


def _ask(client):
    client.ask("remind me to water the plants", timeout=5)


def _tell(client):
    client.send_utterance("remind me to water the plants")


def _relayed(client):
    client.propagate("recognizer_loop:utterance", {"utterances": ["remind me"]})


@pytest.mark.parametrize("say", [_ask, _tell, _relayed], ids=["ask", "send_utterance", "propagate"])
def test_a_link_that_has_carried_an_utterance_is_kept(hub, tmp_path, say):
    """What was asked for on it -- a reminder -- is addressed to the name it has."""
    client, second = _lost_then_back(hub, tmp_path)
    try:
        say(client)
        time.sleep(HOLD * 3)
        assert hub.hub.attempts == 2
        assert client._core._link.transport.reclaim_in() is None
    finally:
        client.close()


def test_the_next_lost_link_is_looked_after_again(hub, tmp_path):
    client, second = _lost_then_back(hub, tmp_path)
    try:
        client.send_utterance("remind me")
        _lose(hub, second)
        hub.session()
        hub.session()
        assert hub.hub.attempts == 4
    finally:
        client.close()


def test_the_second_dial_waits_while_something_is_passing(hub, tmp_path):
    client, second = _lost_then_back(hub, tmp_path)
    try:
        until = time.monotonic() + HOLD * 3
        while time.monotonic() < until:
            hub.call(second.send_bus, "thalovant.tick", {})
            time.sleep(QUIET / 4)
        assert hub.hub.attempts == 2
        client.emit("thalovant.report", {})  # not words: it only puts the dial off a moment
        hub.session()
        assert hub.hub.attempts == 3
    finally:
        client.close()


def test_the_second_dial_waits_while_a_caller_listens(hub, tmp_path):
    client, second = _lost_then_back(hub, tmp_path)
    got: list[str] = []

    def wait_for_it():
        got.append(client.wait_for_event("thalovant.late", timeout=10).data["word"])

    waiting = threading.Thread(target=wait_for_it)
    try:
        waiting.start()
        time.sleep(HOLD * 3)
        assert hub.hub.attempts == 2
        hub.call(second.send_bus, "thalovant.late", {"word": "here"})
        waiting.join(5)
        assert got == ["here"]
        hub.session()
        assert hub.hub.attempts == 3
    finally:
        client.close()
        waiting.join(5)


def test_the_second_dial_does_not_wait_the_redial_ladder(hub, tmp_path, monkeypatch):
    """The redial ladder starts at some seconds, which is right for a hub that went
    away and wrong for a link we close ourselves."""
    monkeypatch.setattr(client_module, "_REDIAL_FIRST_SECONDS", 3.0)  # 1.5 to 4.5 s
    monkeypatch.setattr(hive_module, "HUB_LETS_GO_SECONDS", 6.0)
    client = _client(hub, tmp_path, hub_session_id=NAME)
    try:
        client.connect()
        lost = time.monotonic()
        _lose(hub, hub.session())
        hub.session(timeout=10)
        hub.session(timeout=10)
        assert 6.0 <= time.monotonic() - lost < 7.0
    finally:
        client.close()


def test_a_close_the_hub_never_answers_is_looked_after_again(hub, tmp_path):
    """The link goes silent just as it is replaced: the hub may still hold it."""
    client, second = _lost_then_back(hub, tmp_path, send_timeout=0.3)
    try:

        async def go_deaf():
            second.ws._req.transport.pause_reading()

        hub.call(go_deaf)
        hub.session()  # the second dial
        hub.session(timeout=10)  # and one more, because that close went unanswered
        time.sleep(HOLD * 3)
        assert hub.hub.attempts == 4
    finally:
        client.close()


def test_without_auto_reconnect_nothing_is_dialled_again(hub, tmp_path):
    record = hub.hub.register()
    client = _client(hub, tmp_path, record, hub_session_id=NAME, auto_reconnect=False)
    try:
        client.connect()
        _lose(hub, hub.session())
        _until(lambda: not client._core._link.transport.is_connected(), "never noticed")
        client.connect()
        hub.session()
        time.sleep(HOLD * 2)
        assert hub.hub.attempts == 2
    finally:
        client.close()


def test_close_stops_the_second_dial(hub, tmp_path):
    client = _client(hub, tmp_path, hub_session_id=NAME)
    try:
        client.connect()
        _lose(hub, hub.session())
        hub.session()
    finally:
        client.close()
    time.sleep(HOLD * 2)
    assert hub.hub.attempts == 2


@pytest.mark.parametrize("name", ["", "default", "a::b", "has space", "x" * 129, "café", 7])
def test_a_name_a_hub_could_not_use_is_refused(hub, tmp_path, name):
    with pytest.raises(ValueError, match="hub session id"):
        _client(hub, tmp_path, hub_session_id=name)


def test_a_transport_of_the_callers_own_takes_the_name_itself(hub, tmp_path):
    record = hub.hub.register()
    identity = hub.hub.identity(record)
    transport = hive_module.AsyncHiveMindWSSTransport(identity, useragent="test", session_id=NAME)
    assert transport.session_id == NAME
    with pytest.raises(ValueError, match="to the transport"):
        ThalovantClient(identity, transport=transport, hub_session_id=NAME)
