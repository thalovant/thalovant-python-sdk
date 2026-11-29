"""How an ask ends when nothing is said, against the shared vectors.

`contracts/conformance/no-reply-vectors.json` is part of the parity reference,
so every SDK runs the same cases: handled with nothing said is its own kind of
timeout, and a hub that never said it finished is a plain one.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from thalovant import ThalovantNoReplyError, ThalovantTimeoutError, ThalovantUnansweredError
from test_query_semantics import QueryTransport, client

CONFORMANCE = Path(__file__).resolve().parents[1] / "contracts" / "conformance"


def load_vectors(name: str) -> dict:
    return json.loads((CONFORMANCE / name).read_text(encoding="utf-8"))


VECTORS = load_vectors("no-reply-vectors.json")


@pytest.mark.parametrize("case", VECTORS["cases"], ids=lambda case: case["name"])
def test_an_ask_ends_the_way_its_vector_names(case):
    query = case["transport"] == "query"

    def script(transport):
        for event in case["events"]:
            if query:
                transport.reply(event["type"], event["data"].get("utterance"))
            else:
                transport.bus(event["type"], event["data"])

    transport = QueryTransport(script)
    sdk = client(transport)

    def ask():
        if query:
            return sdk.query("stop", timeout=0.5, query_id="fixture")
        return sdk.ask("stop", timeout=0.5)

    expect = case["expect"]
    if expect["kind"] == "reply":
        assert ask().text == expect["text"]
        return
    error = {"no_reply": ThalovantNoReplyError, "timeout": ThalovantTimeoutError,
             "unanswered": ThalovantUnansweredError}[expect["kind"]]
    with pytest.raises(error) as raised:
        ask()
    if expect["kind"] == "timeout":
        assert not isinstance(raised.value, ThalovantNoReplyError), "the hub never answered"
