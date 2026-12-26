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
    """Watches for a sleep and for another network, for one :meth:`AsyncHubSession.run`."""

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
        #: When the look under way began.
        self._since: float | None = None

    def settle(self) -> None:
        """From here on, a move is one away from the network of this moment."""
        self._here = self._look()
        self._since = None

    async def moved(self) -> None:
        """Return once the computer has moved.

        Another network is told by the next call when this one is cancelled; a
        sleep by :meth:`slept_meanwhile`, to ask right then.
        """
        while True:
            now = self._look()
            if now != self._here:
                self._here = now
                return
            self._since = self._clock()
            await asyncio.sleep(self._look_seconds)
            if self.slept_meanwhile():
                self.settle()
                return

    def slept_meanwhile(self) -> bool:
        """Whether the computer slept during the look a cancelled :meth:`moved` left behind.

        After a sleep every timer is due at once, so another one can end the
        wait first. Told by the clock on the wall: the other one may stop
        during a sleep.
        """
        since, self._since = self._since, None
        return since is not None and self._clock() - since > SLEPT_SECONDS
