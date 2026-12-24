"""How long one question waits for a hub link that dropped.

A question asked while the link is down, or whose link goes before the first
byte of it is written, waits for the link and is then sent. Once any of it
has been handed to the socket it is never sent again: nothing says whether
the hub has it, and a second copy would turn a light off twice or set two
timers.

The numbers are shared by every Thalovant SDK. A link that dropped is usually
back within a second or two; past six, a person has stopped waiting for an
answer and must not get one to a question they gave up on.
"""

from __future__ import annotations

import time
from typing import Callable

from .errors import (
    ThalovantConnectionError,
    ThalovantHubKeyChangedError,
    ThalovantHubRefusedError,
)

#: From the first failure: after this, the question is not sent any more.
WINDOW_SECONDS = 6.0
#: The pause before each new look for the link; the last one repeats.
PAUSES_SECONDS = (0.25, 0.5, 1.0, 1.5, 2.0)
#: The last look is made this long before the window ends, so that a link
#: back late in the window is still used and there is time left to send.
LAST_LOOK_SECONDS = 0.25


def worth_waiting_for(error: BaseException) -> bool:
    """Whether *error* is a link that may come back.

    A hub that refused the credentials, or that answered with another key,
    will say the same thing in six seconds.
    """
    return isinstance(error, ThalovantConnectionError) and not isinstance(
        error, (ThalovantHubRefusedError, ThalovantHubKeyChangedError)
    )


class QuestionWait:
    """One question's wait, opened by its first failure.

    ``deadline`` is the caller's own, on ``clock``: the window never outlasts
    it.
    """

    def __init__(self, deadline: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        window_end = clock() + WINDOW_SECONDS
        #: Nothing of the question is written at or after this.
        self.send_by = min(window_end, deadline)
        #: Whether the whole window is this wait's to spend: only then does
        #: running out say anything about the link.
        self.whole = window_end <= deadline
        self._looks = 0

    def remaining(self) -> float:
        """Seconds left to get the question out."""
        return max(0.0, self.send_by - self._clock())

    def next_pause(self) -> float | None:
        """How long to wait before looking again, or ``None`` once the window is spent."""
        latest = self.remaining() - LAST_LOOK_SECONDS
        if latest <= 0.01:
            return None
        pause = PAUSES_SECONDS[min(self._looks, len(PAUSES_SECONDS) - 1)]
        self._looks += 1
        return min(pause, latest)


class DefaultAskBudget(float):
    """The time left from ask's implicit budget, even after a reconnect.

    A caller-supplied float (including 12.0) is always a hard limit.
    """


RECOVERY_GRACE = 45.0  # The managed listener's maximum unsent queue residence.
