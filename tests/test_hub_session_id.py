"""A lasting hub session id: the name a hub files a connection under, so what it says later --
a reminder -- still arrives after a reconnect."""

from __future__ import annotations

import asyncio
import time

import pytest

import thalovant._hive as hive_module
import thalovant.client as client_module
from fake_hub import HubThread, speak_back
from thalovant import HubSession, ThalovantClient

NAME = "kitchen-speaker-0123456789abcdef"


@pytest.fixture
def hub():
    running = HubThread()
    running.hub.responder = speak_back
    yield running
    running.close()


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(client_module, "_REDIAL_FIRST_SECONDS", 0.05)


def _client(hub, tmp_path, record=None, **kwargs):
    record = record or hub.hub.register()
    return ThalovantClient(hub.hub.identity(record), noise_state_dir=str(tmp_path / "noise"),
                           reply_settle_seconds=0.05, **kwargs)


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
        assert _declared(hub.session()) != first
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
        client.connect()
        assert _declared(hub.session()) == NAME  # asked to
    finally:
        client.close()
    rebuilt = _client(hub, tmp_path, record, hub_session_id=NAME)
    try:
        rebuilt.connect()
        session = hub.session()
        assert _declared(session) == NAME
        # A message that names no session of its own is filed under it too.
        rebuilt.emit("thalovant.test", {})

        async def received():
            message = await asyncio.wait_for(session.received.get(), 5)
            return message["payload"]["context"]["session"]["session_id"]

        assert hub.call(received) == NAME
    finally:
        rebuilt.close()


def test_a_hub_session_that_rebuilds_its_client_keeps_the_name(hub, tmp_path):
    record = hub.hub.register()

    def connect():
        client = _client(hub, tmp_path, record, hub_session_id=NAME)
        client.connect()
        return client

    session = HubSession(connect, warm=False)
    try:
        session.emit("thalovant.test", {})
        first = hub.session()
        session._client.close()
        session.emit("thalovant.test", {})
        second = hub.session()
        assert _declared(first) == _declared(second) == NAME
    finally:
        session.close()


def test_a_lasting_name_dials_no_more_often_than_any_other(hub, tmp_path):
    client = _client(hub, tmp_path, hub_session_id=NAME)
    try:
        client.connect()
        _lose(hub, hub.session())
        hub.session()
        time.sleep(0.5)
        assert hub.hub.attempts == 2
    finally:
        client.close()


@pytest.mark.parametrize("name", ["", "default", "a::b", "has space", "x" * 129, "caf\u00e9", 7])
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
