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

import asyncio
import contextlib
import time
from contextvars import ContextVar
from typing import Any, Callable, TypeVar

from thalovant._cleartext import is_cleartext_refusal

from .errors import (
    ThalovantConnectionError,
    ThalovantHubKeyChangedError,
    ThalovantHubRefusedError,
    _TooLateError,
)

E = TypeVar("E", bound=BaseException)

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
    will say the same thing in six seconds. So will this SDK about a
    ``ws://`` link it refuses to dial.
    """
    return (
        isinstance(error, ThalovantConnectionError)
        and not isinstance(error, (ThalovantHubRefusedError, ThalovantHubKeyChangedError))
        and not is_cleartext_refusal(error)
    )


class QuestionWait:
    """One question's wait, opened by its first failure.

    ``deadline`` is the caller's own, on ``clock``: the window never outlasts
    it.
    """

    def __init__(self, deadline: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        #: When it opened: a link that came up later is not put in doubt by its end.
        self.opened = clock()
        window_end = self.opened + WINDOW_SECONDS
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


class AskBudget(float):
    """The time a session leaves the client for a question, and the window it already opened.

    A question has one window, whichever layer opened it: the client goes on
    in this one instead of starting another. To anything else this is a float.
    """

    window: QuestionWait | None = None


class DefaultAskBudget(AskBudget):
    """The time left from ask's implicit budget, even after a reconnect.

    A caller-supplied float (including 12.0) is always a hard limit.
    """


def handed_over(left: float, wait: QuestionWait | None, *, explicit: bool) -> float:
    """What a session passes on as ``timeout``: the time left, with the window if one is open."""
    if explicit and wait is None:
        return left
    budget = AskBudget(left) if explicit else DefaultAskBudget(left)
    budget.window = wait
    return budget


def unsent(error: E, wait: QuestionWait | None) -> E:
    """Mark *error*: nothing of the question was written, and *wait* is what is left of its window."""
    error.__dict__["_thalovant_unsent"] = True
    error.__dict__["_thalovant_window"] = wait
    return error


def never_sent(error: BaseException) -> bool:
    """Whether the client said that nothing of the question was written."""
    return bool(getattr(error, "_thalovant_unsent", False))


def window_of(error: BaseException) -> QuestionWait | None:
    """The window an error marked by :func:`unsent` left open."""
    wait = getattr(error, "_thalovant_window", None)
    return wait if isinstance(wait, QuestionWait) else None


def ran_out(error: BaseException) -> bool:
    """Whether a question never sent ran out of time, rather than out of a link."""
    return isinstance(error.__cause__, _TooLateError) or not isinstance(error, ThalovantConnectionError)


class SendGate:
    """Whether a question may still be written, asked again as its first byte is about to go.

    A question can stand behind another message for the link's send lock. Its
    time can run out there, and its caller can give up: it is then withdrawn
    unwritten, and the link, which is only busy, is left alone.
    """

    def __init__(self, by: float) -> None:
        #: On ``time.monotonic``: nothing is written at or after this.
        self.by = by
        #: Whether writing it has begun.
        self.written = False
        self._withdrawn = False
        self._queued: asyncio.Future[Any] | None = None

    def check(self) -> None:
        """Raise unless the question may still be written."""
        if self._withdrawn or time.monotonic() >= self.by:
            raise _TooLateError("The question's time ran out before it could be sent; it was not sent.")

    def admit(self) -> None:
        """Called right before the first byte, by whoever writes it."""
        if not self.written:
            self.check()
            self.written = True

    def withdraw(self) -> bool:
        """Take the question back. ``False`` when it is not queued behind another message."""
        self._withdrawn = True
        if self.written or self._queued is None:
            return False
        self._queued.cancel()
        return True

    async def acquire(self, lock: asyncio.Lock) -> None:
        """Take *lock*, waiting no longer than the question has."""
        turn = self._queued = asyncio.ensure_future(lock.acquire())
        try:
            await asyncio.wait({turn}, timeout=max(0.0, self.by - time.monotonic()))
            if not turn.done():
                turn.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await turn
        except BaseException:
            if not turn.cancel() and not turn.cancelled():
                lock.release()
            raise
        if turn.cancelled():
            raise _TooLateError("The question's time ran out before it could be sent; it was not sent.")


#: The gate of the question this context is sending. A context variable, not an
#: argument, so that a transport of the caller's own keeps its signatures.
SEND_GATE: ContextVar[SendGate | None] = ContextVar("thalovant_send_gate", default=None)


RECOVERY_GRACE = 45.0  # The managed listener's maximum unsent queue residence.
