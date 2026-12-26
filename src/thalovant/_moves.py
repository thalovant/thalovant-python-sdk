"""Tells when this computer has moved: it slept, or its network changed.

A link does not survive either, but no word of that comes through: it looks up
until its own ping goes unanswered, half a minute later.
"""
from __future__ import annotations

import asyncio
import contextlib
import socket
import time
from typing import Callable, Optional, Tuple

#: How often to look, in seconds.
LOOK_SECONDS = 2.0
#: A look that took this long by the clock on the wall was a sleep.
SLEPT_SECONDS = 20.0

#: The addresses this computer goes out from, for IPv4 and IPv6.
Addresses = Tuple[Optional[str], Optional[str]]


def own_addresses() -> Addresses:
    """Another address means another network. Nothing is sent.

    A UDP socket only looks up its way out, towards addresses kept for
    documentation.
    """

    def towards(family: int, far: str) -> str | None:
        with contextlib.suppress(OSError):
            with socket.socket(family, socket.SOCK_DGRAM) as probe:
                probe.connect((far, 9))
                return str(probe.getsockname()[0])
        return None

    return towards(socket.AF_INET, "192.0.2.1"), towards(socket.AF_INET6, "2001:db8::1")


class Moves:
    """Looks for a sleep and for another network, for one :meth:`AsyncHubSession.run`."""

    def __init__(
        self,
        look: Callable[[], Addresses] = own_addresses,
        clock: Callable[[], float] = time.time,
        look_seconds: float = LOOK_SECONDS,
    ) -> None:
        self._look = look
        self._clock = clock
        self._look_seconds = look_seconds
        self._here = look()
        self._looked_at = clock()

    def moved(self) -> bool:
        """Look now: whether the computer has moved since the last look. A move is told once.

        The time between two looks is read from the clock on the wall: the
        other one may stop during a sleep.
        """
        here, now = self._look(), self._clock()
        moved = here != self._here or now - self._looked_at > SLEPT_SECONDS
        self._here, self._looked_at = here, now
        return moved

    async def watch(self, look: Callable[[], None]) -> None:
        """Call *look* at every interval, until cancelled."""
        while True:
            await asyncio.sleep(self._look_seconds)
            look()
