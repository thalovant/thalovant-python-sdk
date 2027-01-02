"""One long-lived hub session, kept by policy rather than by luck.

A satellite and a connector each used to keep their own copy of this: a
client rebuilt when it broke, a retry ladder for the unattended attempts, a
liveness probe, and one origin tried before the public path. Each copy got a
detail wrong once -- a dead client left alive with its handler wired, a retry
window opening between two probes -- so the policy lives here, measured on
the appliance, and both consumers take it as it is.

The numbers are the appliance's. The hub link drops a few times a day and
its refusals clear in about a minute, so the ladder starts at ten seconds
and stops at two minutes: a ten-minute ceiling once slept through a whole
recovery, roughly 10.7 hours of dead session in one day. The probe comes
round every minute while a session is held and every five seconds while
none is, so a retry window that opens between two minute marks is honoured
when it opens; measured before that, two 502s from the gateway cost the room
two minutes of silence. A person asking is never held back by the ladder:
every ask tries for itself, and only the unattended attempts back off.
"""
from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import math
import socket
import threading
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Iterator
from urllib.parse import urlsplit

from ._loop import spawn
from ._moves import Moves
from ._question import QuestionWait, handed_over, never_sent, ran_out, window_of, worth_waiting_for
from .errors import (
    ThalovantCleartextRefusedError,
    ThalovantClientKeyRejectedError,
    ThalovantConnectionError,
    ThalovantHubKeyChangedError,
    ThalovantHubRefusedError,
    ThalovantNoReplyError,
    ThalovantRuntimeError,
    ThalovantTimeoutError,
)

log = logging.getLogger("thalovant.session")
_RESOLVER_LOCK = threading.RLock()

__all__ = [
    "AsyncHubSession",
    "HubSession",
    "HubSessionPolicy",
    "LinkDecision",
    "LinkSupervisor",
    "OriginPreference",
    "alive",
    "hub_hostname",
    "preferred_origin",
]


@dataclass(frozen=True)
class HubSessionPolicy:
    """How a session waits: the retry ladder and the probe cadence, in seconds."""

    #: After a failed connect, the wait before the next unattended attempt.
    retry_seconds: float = 10.0
    #: The ladder doubles towards this and stays there.
    retry_ceiling_seconds: float = 120.0
    #: How often a held session is checked for having died while idle.
    probe_seconds: float = 60.0
    #: How often the probe comes round while no session is held.
    probe_down_seconds: float = 5.0
    #: How long :meth:`AsyncHubSession.run` keeps trying through refusals
    #: before it gives up. A connection just created is refused until its hub
    #: has admitted it -- about ninety seconds -- so a refusal is only final
    #: once it has lasted this long.
    refusal_grace_seconds: float = 600.0

    def __post_init__(self) -> None:
        for name in ("retry_seconds", "retry_ceiling_seconds", "probe_seconds", "probe_down_seconds",
                     "refusal_grace_seconds"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        if self.retry_ceiling_seconds < self.retry_seconds:
            raise ValueError("retry ceiling must not be below the initial wait")

    def next_wait(self, current: float) -> float:
        return min(current * 2, self.retry_ceiling_seconds)


@dataclass(frozen=True)
class LinkDecision:
    """What to do after one outcome of keeping a link up.

    ``action`` is ``"hold"`` (the link is up), ``"retry"`` after
    ``wait_seconds``, or ``"give_up"`` for ``reason`` -- ``"refused"``,
    ``"key_changed"`` or ``"client_key_rejected"``.
    """

    action: str
    wait_seconds: float = 0.0
    reason: str | None = None


class LinkSupervisor:
    """How a long-lived link is kept up, as a pure function of what happened and when.

    :meth:`AsyncHubSession.run` asks it after every attempt; every SDK follows
    the same rules (``link-keeping-vectors.json``):

    - ``"up"``: hold, and start the ladder and the refusal clock afresh.
    - ``"dropped"`` (an established link went down): dial again at once.
    - ``"failed"`` (the hub or the network could not be reached): wait the
      ladder's step -- ``retry_seconds``, doubling to
      ``retry_ceiling_seconds`` -- and stop counting refusals.
    - ``"refused"``: the hub turned the credentials away. A new connection is
      refused until its hub admits it, so wait the ladder's step as for a
      failure, until the refusals have lasted ``refusal_grace_seconds`` since
      the first of them; then give up.
    - ``"key_changed"``: the hub's Noise key is not the pinned one. Retrying
      cannot change that, so give up at once.
    - ``"client_key_rejected"``: the hub pinned another key for this client
      and closed the link as an XX handshake ended. No handshake can change
      that either (:class:`ThalovantClientKeyRejectedError`), so give up at
      once.
    """

    OUTCOMES = ("up", "dropped", "failed", "refused", "key_changed", "client_key_rejected")

    def __init__(self, policy: HubSessionPolicy | None = None) -> None:
        self.policy = policy or HubSessionPolicy()
        self._wait = float(self.policy.retry_seconds)
        self._refused_since: float | None = None

    def after(self, outcome: str, now: float) -> LinkDecision:
        """The decision after *outcome*, observed at *now* (seconds, any monotonic origin)."""
        if outcome == "up":
            self._wait = float(self.policy.retry_seconds)
            self._refused_since = None
            return LinkDecision("hold")
        if outcome == "dropped":
            return LinkDecision("retry", 0.0)
        if outcome in ("key_changed", "client_key_rejected"):
            return LinkDecision("give_up", reason=outcome)
        if outcome == "refused":
            if self._refused_since is None:
                self._refused_since = now
            if now - self._refused_since >= self.policy.refusal_grace_seconds:
                return LinkDecision("give_up", reason="refused")
        elif outcome == "failed":
            self._refused_since = None
        else:
            raise ValueError(f"unknown outcome {outcome!r}")
        wait, self._wait = self._wait, self.policy.next_wait(self._wait)
        return LinkDecision("retry", wait)

    def moved(self) -> None:
        """The computer slept or changed network: the ladder counted failures of another one.

        The refusal clock goes on, for a refusal is the hub's own word.
        """
        self._wait = float(self.policy.retry_seconds)


def alive(client: Any) -> bool:
    """Whether *client* still has a live transport, without dialling.

    Best effort and deliberately optimistic: anything unexpected reads as
    alive, because a probe that guessed "dead" would tear down a working
    session on every check. ``connection_info()`` reports the session without
    dialling; a ``healthcheck()`` would reconnect, the wrong question here.
    """
    if client is None:
        return False
    try:
        phase = getattr(client.connection_info(), "phase", None)
    except Exception:  # noqa: BLE001 - optimistic by design: see the docstring
        return True
    return phase not in ("closed", "error") if isinstance(phase, str) else True


class _Dial:
    """One connection attempt in flight, and how it ended."""

    __slots__ = ("done", "client", "error", "spent")

    def __init__(self) -> None:
        self.done = False
        self.client: Any = None
        self.error: BaseException | None = None
        # A question waited a whole window for it in vain.
        self.spent = False


class _DialPending(ThalovantTimeoutError):
    """A caller's time ran out while the dial it waited for was still going."""


_LATE = "The hub link was not back in time; the question was not sent."
_TIME_UP = "The question's timeout ran out before it could be sent; it was not sent."
#: A dial shorter than this is not taken out of the question's timeout.
_NOTICEABLE_SECONDS = 0.05
#: How long the closing of a link the computer moved away from holds up the next dial.
_LEAVE_SECONDS = 0.25
#: How long close() waits for such a closing that is still going on.
_LEFT_CLOSE_SECONDS = 5.0


def _ask_again(error: BaseException, wait: QuestionWait | None, deadline: float) -> QuestionWait | None:
    """The window a failed question may be asked again in; ``None`` when it may not.

    Only one the client says it wrote nothing of, over a link that may come
    back. The window is the one already open, by the client or by the session.
    """
    if not never_sent(error) or ran_out(error) or not worth_waiting_for(error.__cause__ or error):
        return None
    wait = window_of(error) or wait or QuestionWait(deadline)
    return wait if wait.remaining() > 0 else None


class HubSession:
    """One long-lived hub connection, reconnected only when it breaks.

    ``connect`` builds and connects a client (a :class:`ThalovantClient` or
    anything with ``ask``, ``emit``, ``on``, ``connection_info`` and
    ``close``). A broken connection costs one failed call: it is torn down and
    rebuilt before the next call. An admitted call is never replayed because
    Ask can trigger actions and correlation IDs do not promise deduplication.
    Subscriptions made with :meth:`on` are
    wired onto every client the session builds, so a rebuild keeps them.
    """

    def __init__(
        self,
        connect: Callable[[], Any],
        *,
        policy: HubSessionPolicy | None = None,
        clock: Callable[[], float] = time.monotonic,
        warm: bool = True,
        thread_name: str = "thalovant-hub-session",
    ) -> None:
        self._connect_fn = connect
        self.policy = policy or HubSessionPolicy()
        self._client: Any = None
        self._retired: Any = None
        self._closed = False
        # Whether this session has had a link since a question last waited
        # for one in vain: only then does a question wait (_question.py).
        self._link_proven = False
        self._linked_at = 0.0
        self._closing_now = threading.Event()
        # Guards the fields only. It is never held across a dial, which can
        # take a whole handshake timeout to fail: the dial runs on a thread of
        # its own, and whoever wants its client waits on ``_changed``.
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)
        self._dialing: _Dial | None = None
        self._cleanup_lock = threading.Lock()
        # Held for the duration of a call. The client reconnects inside ask()
        # and the transport reports not-connected meanwhile; a probe landing
        # then dropped a live client, and the ask completed on a session
        # nothing referenced -- one leaked permanent session per hit.
        self._busy = threading.Lock()
        self._clock = clock
        self._thread_name = thread_name
        self._retry_at = 0.0
        self._retry_wait = float(self.policy.retry_seconds)
        # Whether the last dial ended in the SDK's own refusal of a ws://
        # link: dialling unattended would only be refused again.
        self._cleartext_refused = False
        self._subscriptions: list[tuple[str, Callable[[Any], None]]] = []
        if warm:
            self.warm()

    # -- state -------------------------------------------------------------

    @property
    def held(self) -> bool:
        """Whether a client is currently held (not whether it is alive)."""
        with self._lock:
            return self._client is not None

    @property
    def retry_at(self) -> float:
        """When the next unattended attempt may go out; 0 when it may now."""
        return self._retry_at

    @property
    def retry_wait(self) -> float:
        """The ladder's current rung."""
        return self._retry_wait

    def on(self, event_name: str, handler: Callable[[Any], None]) -> None:
        """Subscribe on the current client and on every one built after it.

        Registered on the held client before it is remembered: a registration
        the client refuses is not queued for every client after it.
        """
        with self._lock:
            if self._closed:
                raise ThalovantConnectionError("Hub session is closed")
            client = self._client
            if client is not None:
                client.on(event_name, handler)
            self._subscriptions.append((event_name, handler))

    # -- lifecycle ---------------------------------------------------------

    def _begin(self, *, unattended: bool = False) -> tuple[Any, _Dial | None, bool]:
        """The held client, or the dial that will produce one.

        Returns ``(client, None, False)`` while a client is held, else
        ``(None, dial, started)``: the dial already under way, or one started
        here (``started``). There is never more than one.
        """
        with self._lock:
            if self._closed:
                raise ThalovantConnectionError("Hub session is closed")
            if self._client is not None:
                return self._client, None, False
            if self._dialing is not None:
                return None, self._dialing, False
            dial = self._dialing = _Dial()
        try:
            threading.Thread(
                target=self._run_dial, args=(dial, unattended),
                name=self._thread_name, daemon=True,
            ).start()
        except BaseException as error:
            with self._lock:
                self._dialing = None
                dial.error, dial.done = error, True
                self._changed.notify_all()
            raise
        return None, dial, True

    def _run_dial(self, dial: _Dial, unattended: bool) -> None:
        try:
            self._open(dial)
        except BaseException as error:
            dial.error = error
            if unattended and isinstance(error, (TypeError, AttributeError, ImportError)):
                # A transport that cannot be *built* is a fault in the
                # configuration or the installed SDK; it will not fix itself,
                # and swallowing it leaves a client that answers nothing and
                # logs no reason.
                log.error("the hub transport could not be built", exc_info=error)
            elif unattended and isinstance(error, ThalovantCleartextRefusedError):
                # Nor will this. Said once: warm() does not dial again.
                log.error("the hub session does not connect by itself: %s", error)
        finally:
            with self._lock:
                self._dialing = None
                dial.done = True
                self._changed.notify_all()

    def _open(self, dial: _Dial) -> None:
        """One attempt: a connected client, held. Runs on the dial's thread."""
        self._cleanup()
        started = self._clock()
        try:
            client = self._connect_fn()
            refused: BaseException | None = None
            with self._lock:
                if not self._closed:
                    try:
                        for event_name, handler in self._subscriptions:
                            client.on(event_name, handler)
                    except BaseException as error:  # noqa: BLE001 - raised below
                        refused = error
                    else:
                        # Held and finished in one step: a caller that joins
                        # this dial can never be handed a client that was
                        # already taken away again.
                        self._client = dial.client = client
                        self._dialing = None
                        dial.done = True
                        self._link_proven = True
                        self._linked_at = time.monotonic()
                        self._retry_at = 0.0
                        self._retry_wait = float(self.policy.retry_seconds)
                        self._cleartext_refused = False
                        self._changed.notify_all()
                        log.info("hub session opened in %dms", int((self._clock() - started) * 1000))
                        return
                # Not kept: the session was closed while this dialled, or the
                # client cannot carry the subscriptions. It is not leaked.
                self._retired = client
            self._cleanup()
            if refused is not None:
                raise refused
            raise ThalovantConnectionError("Hub session is closed")
        except Exception as error:
            # Back off the unattended probe; the next question still tries
            # for itself.
            with self._lock:
                self._cleartext_refused = isinstance(error, ThalovantCleartextRefusedError)
                self._retry_at = self._clock() + self._retry_wait
                self._retry_wait = self.policy.next_wait(self._retry_wait)
            raise

    def _await(self, dial: _Dial, until: float | None) -> Any:
        """The client *dial* produces, waited for until *until* or a ``close()``.

        *until* is on ``time.monotonic``; ``None`` waits as long as the dial takes.
        """
        with self._changed:
            timeout = None
            if until is not None and math.isfinite(until):
                timeout = max(0.0, until - time.monotonic())
            self._changed.wait_for(lambda: dial.done or self._closed, timeout)
            if self._closed:
                raise ThalovantConnectionError("Hub session is closed")
            if not dial.done:
                raise _DialPending(_LATE)
            if dial.error is not None:
                raise dial.error
            return dial.client

    def _ensure(self) -> Any:
        client, dial, _ = self._begin()
        return client if dial is None else self._await(dial, None)

    def warm(self) -> None:
        """Open the connection off-path so no interaction pays for it.

        A no-op inside the retry window, and while a dial is already under
        way. A handshake that is going to time out takes its full timeout to
        say so, and every wake word warms while every utterance asks, so an
        unreachable hub was dialled twice for one question: measured at
        thirteen seconds between the wake word and "I could not reach the
        hub". The utterance still asks for itself, so what this drops is the
        duplicate, not the attempt.

        After :class:`~thalovant.errors.ThalovantCleartextRefusedError` it
        does nothing more: only the caller can change that answer. A call
        still tries, and raises it.
        """
        with self._lock:
            if self._closed or self._cleartext_refused or self._clock() < self._retry_at:
                return
            if self._client is not None or self._dialing is not None:
                return
        with contextlib.suppress(ThalovantConnectionError):  # closed just now
            self._begin(unattended=True)

    def probe(self) -> None:
        """Rebuild a connection that died while nobody was speaking.

        The link drops a few times a day, and the client's own reconnect does
        not always beat the next call to it. Whichever call lands on the gap
        pays the full reply timeout and is lost; noticing it out here costs
        nothing and moves the reconnect off the path a person is waiting on.
        """
        if not self._busy.acquire(blocking=False):
            return  # a call is in flight; whatever it finds, it handles
        try:
            with self._lock:
                client = self._client
                dead = client is not None and not alive(client)
            if dead:
                log.info("hub session went away while idle; rebuilding")
                self._drop(client)
        finally:
            self._busy.release()
        if not self.held and self._clock() >= self._retry_at:
            self.warm()

    def probe_delay(self) -> float:
        """How long the probe loop should wait before its next look."""
        return float(self.policy.probe_seconds if self.held else self.policy.probe_down_seconds)

    def _cleanup(self, *, wait: bool = True) -> None:
        # Failed close retains ownership; a later call must finish retirement
        # before building another client. With ``wait`` off, a retirement
        # that is already going on (the dial's own thread makes it) is left to
        # finish rather than waited for.
        if not self._cleanup_lock.acquire(blocking=wait):
            return
        try:
            if self._retired is not None:
                self._retired.close()
                self._retired = None
        finally:
            self._cleanup_lock.release()

    def _drop(self, client: Any) -> None:
        """Close *client*, but only while it is still the one held.

        The judgement that a session is dead and the act of closing it happen
        at different moments, and a call or the probe can have replaced it in
        between. Closing whatever is current then would tear down the
        replacement, possibly with a call in flight on it.
        """
        if client is None:
            return
        with self._lock:
            if self._client is not client:
                return
            self._retired, self._client = client, None
        self._cleanup()

    def _set_aside(self, client: Any) -> None:
        """Stop holding *client*; the next dial closes it first, on its own thread.

        For a question about to dial: a dead link can take seconds to close,
        and they are not the question's to lose.
        """
        with self._lock:
            if self._client is client and client is not None:
                self._retired, self._client = client, None

    def _window_spent(self, wait: QuestionWait, dial: _Dial | None = None) -> None:
        """A question's window ran out: the next one does not wait, unless a link came up meanwhile."""
        with self._lock:
            if not wait.whole or self._linked_at > wait.opened:
                return
            self._link_proven = False
            if dial is not None and not dial.done:
                dial.spent = True

    def close(self) -> None:
        """Retire this session after its admitted call finishes.

        A queued warm or probe cannot reopen a closed session. Create a new
        HubSession to resume. Close may wait for an admitted call's budget,
        but not for a dial: a question waiting for one is released, and a
        client whose dial ends after this is closed where it was built.
        """
        with self._lock:
            self._closed = True
            self._changed.notify_all()
        self._closing_now.set()
        with self._busy:
            with self._lock:
                client, self._client = self._client, None
            if client is not None:
                self._retired = client
            self._cleanup(wait=False)

    # -- calls -------------------------------------------------------------

    def ask(self, text: str, **kwargs: Any) -> Any:
        """``client.ask`` on a live session, without replaying an ambiguous call.

        A question asked while a link that was up is down waits for the link
        to come back, for up to six seconds and never past ``timeout``, and is
        then sent. So does one whose link goes before the first byte of it is
        written. One that may have reached the hub is never sent again.
        ``timeout`` covers all of it, a wait behind another call included.
        """
        return self._call("ask", text, **kwargs)

    def emit(self, event_type: str, data: Any = None, context: Any = None) -> Any:
        """``client.emit`` on a live session; a dead socket is dropped, not retried.

        An event can reach the hub before the response that says so reaches
        the client (the HTTP path loses a response now and then), and an
        event carries no identifier a hub could deduplicate on. The caller's
        outbox, which keeps the envelope until it is accepted, is where a
        retry belongs.
        """
        return self._call("emit", event_type, data, context)

    def _call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        if method == "ask":
            return self._call_ask(*args, **kwargs)
        fresh: Any = None
        while True:
            # The link is waited for before admission: an event has no
            # deadline, and one holding admission through a dial that hangs
            # would hold every question behind it.
            _, dial, _ = self._begin()
            if dial is not None:
                fresh = self._await(dial, None)
            # Admission includes choosing the client. A caller queued behind a
            # failed call must not keep the retired client it observed earlier;
            # a probe must not close a client during admission either.
            with self._busy:
                with self._lock:
                    if self._closed:
                        raise ThalovantConnectionError("Hub session is closed")
                    held = self._client
                    stale = held is not None and held is not fresh and not alive(held)
                if stale:
                    self._drop(held)
                elif held is not None:
                    return self._invoke(held, method, args, kwargs)

    def _call_ask(self, *args: Any, **kwargs: Any) -> Any:
        began = time.monotonic()
        deadline = began + float(kwargs.get("timeout", 12.0))
        if math.isfinite(deadline):
            left = min(threading.TIMEOUT_MAX, max(0.0, deadline - time.monotonic()))
            if not self._busy.acquire(timeout=left):
                raise ThalovantTimeoutError(
                    "Another call held the hub session for this question's whole timeout; "
                    "the question was not sent."
                )
        else:
            self._busy.acquire()
        try:
            with self._lock:
                held = self._client
                stale = held is not None and not alive(held)
            if stale:
                self._set_aside(held)
            wait: QuestionWait | None = None
            again = False
            while True:
                client, given = self._client_for_question(kwargs, deadline, began, wait)
                try:
                    return client.ask(*args, **given)
                except (ThalovantRuntimeError, ThalovantNoReplyError):
                    raise  # the hub answered: see _invoke
                except Exception as error:
                    if never_sent(error) and ran_out(error) and alive(client):
                        raise  # it stood in line until its time was up; the link is good
                    wait = _ask_again(error, wait, deadline)
                    pause = wait.next_pause() if wait is not None and again else 0.0
                    if wait is None or pause is None or self._closed:
                        self._drop(client)
                        raise
                    self._set_aside(client)
                    if self._closing_now.wait(pause):
                        raise  # close() is waiting for this call, and closes what is left
                    again = True
        finally:
            self._busy.release()

    def _invoke(self, client: Any, method: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        try:
            return getattr(client, method)(*args, **kwargs)
        except (ThalovantRuntimeError, ThalovantNoReplyError):
            # A refusal, or a request handled with nothing to say: either one
            # is the hub answering, which proves a live, authenticated session.
            raise
        except Exception:
            self._drop(client)
            # No hub deduplication contract exists for Ask or Emit.
            # A lost response cannot prove the command was not accepted.
            raise

    def _client_for_question(
        self, kwargs: dict[str, Any], deadline: float, began: float, wait: QuestionWait | None = None,
    ) -> tuple[Any, dict[str, Any]]:
        """The client to ask on, waiting for a link that dropped to come back.

        Returns it with *kwargs*, their ``timeout`` shortened by what has
        passed since *began*, and carrying the window when one is open. A
        dial is waited for no longer than the question has: its own
        ``timeout`` when it started the dial, the recovery window when the
        link had been up and somebody else's redial is under way. A dial that
        outlasts the question goes on, and its client is held for the next call.
        """
        waited = wait is not None
        while True:
            client, dial, started = self._begin()
            if dial is not None:
                waited = True
                if not started:
                    if dial.spent and not dial.done:
                        raise _DialPending(_LATE)
                    if wait is None and self._link_proven:
                        wait = QuestionWait(deadline)
                try:
                    client = self._await(dial, deadline if wait is None else wait.send_by)
                except _DialPending:
                    if wait is not None:
                        self._window_spent(wait, dial)
                    raise
                except ThalovantConnectionError as error:
                    if self._closed or not self._link_proven or not worth_waiting_for(error):
                        raise
                    if wait is None:
                        wait = QuestionWait(deadline)
                    pause = wait.next_pause()
                    if pause is None:
                        self._window_spent(wait)
                        raise
                    if self._closing_now.wait(pause):
                        raise
                    continue
            if wait is not None and wait.remaining() <= 0:
                raise ThalovantConnectionError(_LATE)
            now = time.monotonic()
            if deadline - now <= 0:
                raise ThalovantConnectionError(_LATE) if waited else ThalovantTimeoutError(_TIME_UP)
            if wait is None and now - began < _NOTICEABLE_SECONDS:
                return client, kwargs  # a wait that took no time costs the question none
            return client, {
                **kwargs, "timeout": handed_over(deadline - now, wait, explicit="timeout" in kwargs),
            }


class AsyncHubSession:
    """One long-lived hub connection on asyncio, kept by policy: :class:`HubSession`'s twin.

    ``connect`` builds and connects a client -- an
    :class:`~thalovant.AsyncThalovantClient`, or anything with ``on``,
    ``reply``, ``ask``, ``emit`` and ``close`` -- and returns it;
    :meth:`for_identity` builds that for an identity. Subscriptions made with
    :meth:`on` are wired onto every client the session builds.

    :meth:`connect` makes one attempt. :meth:`run` stays connected until
    :meth:`close`: after a failed attempt it waits ``retry_seconds``, doubling
    up to ``retry_ceiling_seconds``, and a held link is looked at every
    ``probe_seconds``. When the computer has slept or changed network,
    :meth:`run` replaces a held link without waiting for its ping to go
    unanswered, once no call is under way on it; with no link, it dials at
    once and starts the ladder afresh. A link that :meth:`connect` already
    opened is the one :meth:`run` keeps; it does not dial again. A hub that refuses the
    credentials is retried like any other failure until the refusals have
    lasted ``refusal_grace_seconds`` -- a new connection is refused until its
    hub admits it -- and then :meth:`run` raises
    :class:`~thalovant.errors.ThalovantHubRefusedError`. A hub whose Noise key
    is not the pinned one ends :meth:`run` at once with
    :class:`~thalovant.errors.ThalovantHubKeyChangedError`: retrying cannot
    change it. So does a hub that refuses this client's own key -- it pinned
    another one for the connection -- with
    :class:`~thalovant.errors.ThalovantClientKeyRejectedError`. And so does a
    ``ws://`` link this SDK refuses to dial, with
    :class:`~thalovant.errors.ThalovantCleartextRefusedError`.
    :class:`LinkSupervisor` holds the rules for what a hub says. A close with a refusal code
    within ``settle_seconds`` (0.75) of the handshake, before the hub has sent
    anything that authenticates, is a refusal: a hub that does not know the
    client's key says so only that way.
    Every attempt, drop and recovery is logged at DEBUG on
    ``thalovant.session``; what deserves more is for the application to say.
    """

    def __init__(
        self,
        connect: Callable[[], Awaitable[Any]],
        *,
        policy: HubSessionPolicy | None = None,
        clock: Callable[[], float] = time.monotonic,
        settle_seconds: float = 0.75,
    ) -> None:
        if not math.isfinite(settle_seconds) or settle_seconds < 0:
            raise ValueError("settle_seconds must be finite and not negative")
        self._connect_fn = connect
        self.policy = policy or HubSessionPolicy()
        self._clock = clock
        #: How long a new link must stay up before it counts: a hub that does
        #: not know the client's static key says so only by closing right
        #: after the handshake.
        self.settle_seconds = settle_seconds
        self._client: Any = None
        self._closed = False
        # As HubSession's: only a session that has had a link waits for one.
        self._link_proven = False
        self._linked_at = 0.0
        self._subscriptions: list[tuple[str, Callable[[Any], Any]]] = []
        # (event, handler, subscription, client) for every binding made.
        self._bound: list[tuple[str, Callable[[Any], Any], Any, Any]] = []
        self._state_callbacks: list[Callable[[bool], Any]] = []
        self._state = False
        self._supervisor = LinkSupervisor(self.policy)
        self._lock: asyncio.Lock | None = None
        self._wake: asyncio.Event | None = None
        # The one attempt under way, and how many callers are waiting for it.
        self._dialing: asyncio.Future[None] | None = None
        self._dial_waiters = 0
        # An attempt a question waited a whole window for in vain.
        self._spent_dial: asyncio.Future[None] | None = None
        self._shut_event: asyncio.Event | None = None
        # The calls under way, and what tells run() that the last one ended.
        self._calls = 0
        self._quiet: asyncio.Event | None = None
        # What run() looks with, the moves seen so far, and how many of them
        # the last dial came after: a link dialled before the last move is
        # one the computer left behind.
        self._moves: Moves | None = None
        self._moves_seen = 0
        self._dialed_after = 0
        # The client a dial is settling: not held yet, but on() binds to it.
        self._settling: Any = None
        # The closing of links left behind, which close() sees to the end.
        self._leaving: set[asyncio.Future[None]] = set()

    @classmethod
    def for_identity(
        cls,
        identity: Any,
        *,
        session: Any = None,
        policy: HubSessionPolicy | None = None,
        settle_seconds: float = 0.75,
        **client_kwargs: Any,
    ) -> AsyncHubSession:
        """A session whose clients connect with *identity*, over *session* when given."""
        from .client import AsyncThalovantClient

        async def connect() -> Any:
            client = AsyncThalovantClient(identity, session=session, **client_kwargs)
            try:
                await client.connect()
            except BaseException:
                with contextlib.suppress(Exception):
                    await client.close()
                raise
            return client

        return cls(connect, policy=policy, settle_seconds=settle_seconds)

    # -- state -------------------------------------------------------------

    @property
    def held(self) -> bool:
        """Whether a client is currently held (not whether it is alive)."""
        return self._client is not None

    @property
    def connected(self) -> bool:
        """Whether a client is held and its link is up."""
        return self._client is not None and _alive_now(self._client)

    @property
    def client(self) -> Any:
        """The client currently held, if any."""
        return self._client

    def on_state_change(self, callback: Callable[[bool], Any]) -> Callable[[], None]:
        """Call *callback* with ``True``/``False`` whenever the link comes up or goes down."""
        self._state_callbacks.append(callback)

        def unsubscribe() -> None:
            with contextlib.suppress(ValueError):
                self._state_callbacks.remove(callback)

        return unsubscribe

    def _set_state(self, up: bool) -> None:
        if up == self._state:
            return
        self._state = up
        for callback in tuple(self._state_callbacks):
            try:
                result = callback(up)
                if asyncio.iscoroutine(result):
                    spawn(result, "a state callback raised", log)
            except Exception:
                log.exception("a state callback raised")

    def on(self, event_name: str, handler: Callable[[Any], Any]) -> Callable[[], None]:
        """Subscribe on the current client and on every one built after it. Returns an unsubscriber."""
        if self._closed:
            raise ThalovantConnectionError("Hub session is closed")
        entry = (event_name, handler)
        self._subscriptions.append(entry)
        client = self._client if self._client is not None else self._settling
        if client is not None:
            self._bind(client, event_name, handler)

        def unsubscribe() -> None:
            with contextlib.suppress(ValueError):
                self._subscriptions.remove(entry)
            for bound in tuple(self._bound):
                if bound[0] == event_name and bound[1] is handler:
                    self._bound.remove(bound)
                    _close_subscription(bound[2])

        return unsubscribe

    def _bind(self, client: Any, event_name: str, handler: Callable[[Any], Any]) -> None:
        self._bound.append((event_name, handler, client.on(event_name, handler), client))

    # -- lifecycle -----------------------------------------------------------

    def _guard(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    def _waker(self) -> asyncio.Event:
        if self._wake is None:
            self._wake = asyncio.Event()
        return self._wake

    def _shut(self) -> asyncio.Event:
        if self._shut_event is None:
            self._shut_event = asyncio.Event()
            if self._closed:
                self._shut_event.set()
        return self._shut_event

    def _enlist(self) -> asyncio.Future[None]:
        """The attempt under way, or a new one, with the caller counted as waiting for it."""
        dial = self._dialing
        if dial is None or dial.done():
            dial = self._dialing = asyncio.ensure_future(self._dial_once())
            dial.add_done_callback(_consume)
            self._dial_waiters = 0
        self._dial_waiters += 1
        return dial

    def _leave(self, dial: asyncio.Future[None]) -> None:
        """A caller stops waiting for *dial*; the last one to go ends it."""
        if self._dialing is dial and not dial.done():
            self._dial_waiters -= 1
            if self._dial_waiters <= 0:
                self._dialing = None
                dial.cancel()

    async def _wait_dial(self, dial: asyncio.Future[None], timeout: float | None) -> bool:
        """Wait for *dial*; ``False`` when *timeout* ran out first.

        A caller that is cancelled, that runs out of time, or whose session is
        closed leaves the attempt without ending it for anyone else.
        """
        shut = asyncio.ensure_future(self._shut().wait())
        waiting: set[asyncio.Future[Any]] = {dial, shut}
        try:
            # asyncio.wait, so that a caller's own cancellation is not the dial's.
            await asyncio.wait(waiting, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError:
            self._leave(dial)
            raise
        finally:
            shut.cancel()
        if self._closed:
            self._leave(dial)
            raise ThalovantConnectionError("Hub session is closed")
        if not dial.done():
            self._leave(dial)
            return False
        return True

    def _finished(self, dial: asyncio.Future[None]) -> None:
        """Raise why *dial* ended without a link, or return when there is one."""
        if dial.cancelled():
            raise ThalovantConnectionError("The hub connection was cancelled.")
        dial.result()
        if self._closed or self._client is None:
            raise ThalovantConnectionError(
                "Hub session is closed" if self._closed else "The hub link ended as it came up."
            )

    async def connect(self) -> None:
        """Make one attempt: return with a live link, or raise why there is none.

        Callers that overlap share the attempt. A caller that is cancelled
        leaves it; the last one to leave cancels it, and so does :meth:`close`.

        Raises :class:`ThalovantHubRefusedError` when the hub turns the
        credentials away, :class:`ThalovantCleartextRefusedError` for a
        ``ws://`` link this SDK does not dial, and
        :class:`ThalovantConnectionError` (or :class:`ThalovantTimeoutError`)
        for everything else.
        """
        if self._closed:
            raise ThalovantConnectionError("Hub session is closed")
        if self._client is not None and _alive_now(self._client):
            return
        dial = self._enlist()
        await self._wait_dial(dial, None)
        self._finished(dial)

    async def _dial_once(self) -> None:
        async with self._guard():
            if self._closed:
                raise ThalovantConnectionError("Hub session is closed")
            if self._client is not None:
                if _alive_now(self._client):
                    return
                await self._drop()
            log.debug("hub link: connecting")
            self._look()
            self._dialed_after = self._moves_seen
            try:
                client = await self._connect_fn()
            except ThalovantCleartextRefusedError:
                # run() may be waiting out its ladder after another failure;
                # this one it has to say at once.
                self._waker().set()
                raise
            try:
                if self._closed:
                    raise ThalovantConnectionError("Hub session is closed")
                for event_name, handler in self._subscriptions:
                    self._bind(client, event_name, handler)
                self._settling = client
                await self._settle(client)
                if self._closed:
                    raise ThalovantConnectionError("Hub session is closed")
            except BaseException:
                self._settling = None
                await self._retire(client)
                raise
            self._settling = None
            self._client = client
            self._link_proven = True
            self._linked_at = time.monotonic()
            self._supervisor.after("up", self._clock())
            log.debug("hub link: up")
            self._set_state(True)

    async def _settle(self, client: Any) -> None:
        stopped = _stopped_event(client)
        if stopped is None or self.settle_seconds <= 0:
            return
        try:
            await asyncio.wait_for(asyncio.shield(stopped.wait()), self.settle_seconds)
        except asyncio.TimeoutError:
            return
        if _refused(client):
            from ._hive import refusal_after_handshake

            raise refusal_after_handshake(getattr(getattr(client, "_link", None), "transport", None))
        raise ThalovantConnectionError("The hub closed the link right after the handshake.")

    async def run(self) -> None:
        """Stay connected until :meth:`close`, by policy; see the class docstring."""
        await self._run_watching(Moves())

    def _look(self) -> bool:
        """Look whether the computer has moved, while :meth:`run` is at work."""
        if self._moves is None or not self._moves.moved():
            return False
        self._moves_seen += 1
        self._supervisor.moved()
        return True

    def _look_and_wake(self) -> None:
        if self._look():
            self._waker().set()

    @property
    def _left_behind(self) -> bool:
        """Whether the computer has moved since the last dial began."""
        return self._dialed_after != self._moves_seen

    async def _run_watching(self, moves: Moves) -> None:
        self._moves = moves
        # Beside everything else, so that a sleep during a dial is seen too.
        watching = asyncio.ensure_future(moves.watch(self._look_and_wake))
        try:
            await self._keep_up()
        finally:
            watching.cancel()
            self._moves = None

    async def _keep_up(self) -> None:
        wake = self._waker()
        quiet = self._quiet = asyncio.Event()
        while not self._closed:
            client = self._client
            if client is not None and _alive_now(client):
                quiet.clear()
                if self._left_behind and not self._calls:
                    await self._leave_behind(client)
                    continue
                events = [wake, quiet]
                stopped = _stopped_event(client)
                if stopped is not None:
                    events.append(stopped)
                await _first_of(events, self.policy.probe_seconds)
                self._look()  # after a sleep this wait can end before the next look
                wake.clear()
                if self._closed:
                    break
                if self._client is not None and not _alive_now(self._client):
                    log.debug("hub link: dropped")
                    async with self._guard():
                        await self._drop()
                continue
            try:
                await self.connect()
            except ThalovantHubKeyChangedError as changed:
                log.debug("hub link: the hub's key changed (%s)", changed)
                self._supervisor.after("key_changed", self._clock())
                raise
            except ThalovantClientKeyRejectedError as rejected:
                log.debug("hub link: the hub refused this client's key (%s)", rejected)
                self._supervisor.after("client_key_rejected", self._clock())
                raise
            except ThalovantCleartextRefusedError as refused:
                # Not the hub's word, so not the supervisor's to judge: nothing
                # was dialled, and only the caller can change it.
                log.debug("hub link: not dialled (%s)", refused)
                raise
            except ThalovantHubRefusedError as refusal:
                log.debug("hub link: refused (%s)", refusal)
                decision = self._supervisor.after("refused", self._clock())
                if decision.action == "give_up":
                    raise
            except (ThalovantConnectionError, ThalovantTimeoutError, OSError) as failure:
                log.debug("hub link: attempt failed (%s)", failure)
                decision = self._supervisor.after("failed", self._clock())
            else:
                continue
            if self._closed or (self._client is not None and _alive_now(self._client)):
                continue
            if self._left_behind:  # it moved during the attempt, which says nothing of here
                self._supervisor.moved()
                continue
            log.debug("hub link: next attempt in %.0fs", decision.wait_seconds)
            wake.clear()
            await _first_of([wake], decision.wait_seconds)

    async def _leave_behind(self, client: Any) -> None:
        """Let go of a link the computer moved away from.

        Its closing handshake may never be answered, so it does not hold up
        the next dial for longer than :data:`_LEAVE_SECONDS`.
        """
        async with self._guard():
            if self._client is not client or self._calls:
                return
            log.debug("hub link: replaced, the computer slept or changed network")
            self._client = None
            self._set_state(False)
            closing = asyncio.ensure_future(self._close_left(client))
            self._leaving.add(closing)
            closing.add_done_callback(self._leaving.discard)
            await asyncio.wait({closing}, timeout=_LEAVE_SECONDS)

    async def _close_left(self, client: Any) -> None:
        """Close a link left behind; only :meth:`close` cuts this short.

        Its handlers stay known until then, so that unsubscribing one still
        takes it off this link too.
        """
        try:
            for _ in range(2):
                with contextlib.suppress(Exception):
                    await client.close()
                    return
        finally:
            self._forget(client)

    def _forget(self, client: Any) -> None:
        self._bound = [bound for bound in self._bound if bound[3] is not client]

    async def _drop(self) -> None:
        client, self._client = self._client, None
        self._set_state(False)
        if client is not None:
            await self._retire(client)

    async def _retire(self, client: Any) -> None:
        self._forget(client)
        # Run to the end even when this is cancelled again meanwhile: a client
        # nobody holds is not closed by anyone else.
        closing = asyncio.ensure_future(client.close())
        closing.add_done_callback(_consume)
        with contextlib.suppress(Exception):
            await asyncio.shield(closing)

    async def close(self) -> None:
        """Close the link and stop :meth:`run`. A closed session cannot be reopened."""
        self._closed = True
        self._waker().set()
        self._shut().set()
        # An attempt under way is ended, not waited for: it holds the guard
        # until its handshake is over, and retires whatever it built itself.
        dial = self._dialing
        if dial is not None and not dial.done():
            dial.cancel()
        await self._drop()
        if self._leaving:
            _done, late = await asyncio.wait(set(self._leaving), timeout=_LEFT_CLOSE_SECONDS)
            for closing in late:
                closing.cancel()
            if late:
                await asyncio.wait(late, timeout=_LEAVE_SECONDS)

    # -- calls ---------------------------------------------------------------

    async def ask(self, text: str, **kwargs: Any) -> Any:
        """``client.ask`` on a live link, without replaying an ambiguous call.

        A question asked while a link that was up is down waits for the link
        to come back, as :meth:`HubSession.ask` does.
        """
        with self._under_way():
            return await self._call_ask(text, **kwargs)

    async def emit(self, event_type: str, data: Any = None, context: Any = None) -> Any:
        """``client.emit`` on a live link; a dead socket is dropped, not retried."""
        return await self._call("emit", event_type, data, context)

    async def reply(self, event: Any, msg_type: str, data: Any = None, context: Any = None) -> Any:
        """``client.reply``: answer a message back along the route it came."""
        return await self._call("reply", event, msg_type, data, context)

    @contextlib.contextmanager
    def _under_way(self) -> Iterator[None]:
        """A call that :meth:`run` does not take the link from under."""
        self._calls += 1
        try:
            yield
        finally:
            self._calls -= 1
            if not self._calls and self._quiet is not None:
                self._quiet.set()

    async def _call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        with self._under_way():
            return await self._call_now(method, *args, **kwargs)

    async def _call_now(self, method: str, *args: Any, **kwargs: Any) -> Any:
        if self._client is None or not _alive_now(self._client):
            await self.connect()
        client = self._client
        if client is None:
            raise ThalovantConnectionError("The hub link ended as it came up.")
        try:
            return await getattr(client, method)(*args, **kwargs)
        except (ThalovantRuntimeError, ThalovantNoReplyError):
            # A refusal, or a request handled with nothing to say: either one is
            # the hub answering, which proves a live, authenticated session.
            raise
        except Exception:
            # Not from under another call: if the link is gone, that one finds out.
            if self._calls <= 1 or not _alive_now(client):
                await self._drop_if_held(client)
            raise

    async def _drop_if_held(self, client: Any) -> None:
        async with self._guard():
            if self._client is client:
                await self._drop()

    def _window_spent(self, wait: QuestionWait, dial: asyncio.Future[None] | None = None) -> None:
        """A question's window ran out: the next one does not wait, unless a link came up meanwhile."""
        if not wait.whole or self._linked_at > wait.opened:
            return
        self._link_proven = False
        if dial is not None and self._dialing is dial:
            self._spent_dial = dial

    async def _call_ask(self, *args: Any, **kwargs: Any) -> Any:
        deadline = time.monotonic() + float(kwargs.get("timeout", 12.0))
        wait: QuestionWait | None = None
        again = False
        while True:
            given = kwargs
            if wait is not None or self._client is None or not _alive_now(self._client):
                given = await self._link_for_question(kwargs, deadline, wait)
            client = self._client
            if client is None:
                raise ThalovantConnectionError("The hub link ended as it came up.")
            try:
                return await client.ask(*args, **given)
            except (ThalovantRuntimeError, ThalovantNoReplyError):
                raise  # the hub answered: see _call
            except Exception as error:
                if never_sent(error) and ran_out(error) and _alive_now(client):
                    raise  # it stood in line until its time was up; the link is good
                wait = _ask_again(error, wait, deadline)
                pause = wait.next_pause() if wait is not None and again else 0.0
                if wait is None or pause is None or self._closed:
                    await self._drop_if_held(client)
                    raise
                # Retired no longer than the window lasts, then in the background.
                retiring = asyncio.ensure_future(self._drop_if_held(client))
                retiring.add_done_callback(_consume)
                await asyncio.wait({retiring}, timeout=wait.remaining())
                if not await self._paused(min(pause, wait.remaining())):
                    raise
                again = True

    async def _paused(self, seconds: float) -> bool:
        """Wait before another look for the link; ``False`` when the session was closed meanwhile."""
        until = time.monotonic() + seconds
        # Sliced, so that a close() ends the wait.
        while not self._closed and time.monotonic() < until:  # noqa: ASYNC110
            await asyncio.sleep(min(0.05, max(0.0, until - time.monotonic())))
        return not self._closed

    async def _link_for_question(
        self, kwargs: dict[str, Any], deadline: float, wait: QuestionWait | None = None,
    ) -> dict[str, Any]:
        """Connect for a question, waiting for a link that dropped to come back.

        Returns the question's *kwargs*, their ``timeout`` shortened by the
        wait, and carrying the window when one is open.
        """
        waited = wait is not None
        began = time.monotonic()
        while True:
            under_way = self._dialing
            joining = under_way is not None and not under_way.done()
            if joining:
                if under_way is self._spent_dial:
                    raise ThalovantConnectionError(_LATE)
                if wait is None and self._link_proven:
                    wait = QuestionWait(deadline)
            limit: float | None = wait.remaining() if wait is not None else deadline - time.monotonic()
            if limit is not None and not math.isfinite(limit):
                limit = None
            if self._closed:
                raise ThalovantConnectionError("Hub session is closed")
            if self._client is not None and _alive_now(self._client):
                dial = None
            else:
                dial = self._enlist()
                if not await self._wait_dial(dial, limit):
                    if wait is not None:
                        self._window_spent(wait, dial)
                    raise ThalovantConnectionError(_LATE) from ThalovantTimeoutError(
                        "Hub connection deadline expired."
                    )
            try:
                if dial is not None:
                    waited = True
                    self._finished(dial)
            except (ThalovantConnectionError, ThalovantTimeoutError) as error:
                may_return = isinstance(error, ThalovantTimeoutError) or worth_waiting_for(error)
                if self._closed or not self._link_proven or not may_return:
                    raise
                if wait is None:
                    wait = QuestionWait(deadline)
                pause = wait.next_pause()
                if pause is None:
                    self._window_spent(wait)
                    raise
                if not await self._paused(pause):
                    raise
                continue
            if not waited:
                return kwargs
            if wait is not None and wait.remaining() <= 0:
                raise ThalovantConnectionError(_LATE)
            left = deadline - time.monotonic()
            if left <= 0:
                raise ThalovantConnectionError(_LATE)
            if wait is None and deadline - left - began < _NOTICEABLE_SECONDS:
                return kwargs  # a dial that took no time costs the question none
            return {**kwargs, "timeout": handed_over(left, wait, explicit="timeout" in kwargs)}


async def _first_of(events: list[asyncio.Event], timeout: float) -> None:
    """Wait for any of *events*, or for *timeout*."""
    waiters = [asyncio.ensure_future(event.wait()) for event in events]
    try:
        await asyncio.wait(waiters, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for waiter in waiters:
            waiter.cancel()


def _consume(future: asyncio.Future[Any]) -> None:
    """Read a finished attempt's outcome, so that one nobody waited for is not reported as lost."""
    if not future.cancelled():
        future.exception()


def _alive_now(client: Any) -> bool:
    """Whether *client* still has a live link, without dialling or awaiting."""
    link = getattr(client, "_link", None)
    if link is not None:
        try:
            phase = link.connection_info().phase
        except Exception:  # noqa: BLE001 - optimistic by design, as alive()
            return True
        return phase not in ("closed", "error")
    return alive(client) if not inspect.iscoroutinefunction(getattr(client, "connection_info", None)) else True


def _stopped_event(client: Any) -> asyncio.Event | None:
    link = getattr(client, "_link", None)
    stopped = getattr(link, "stopped", None)
    return stopped() if callable(stopped) else None


def _refused(client: Any) -> bool:
    transport = getattr(getattr(client, "_link", None), "transport", None)
    return bool(getattr(transport, "closed_refused", False))


def _close_subscription(subscription: Any) -> None:
    close = getattr(subscription, "close", subscription)
    if callable(close):
        with contextlib.suppress(Exception):
            close()


# -- one origin before the public path ------------------------------------


def hub_hostname(default_master: Any) -> str:
    """The bare hostname out of an identity's master address.

    It arrives as a URL (``wss://<uuid>.thalovant.io``) and the resolver needs
    the host on its own. ``""`` for anything unrecognisable, which a caller
    treats as "no shortcut available" rather than guessing.
    """
    text = str(default_master or "").strip()
    if not text:
        return ""
    try:
        return urlsplit(text if "://" in text else "wss://" + text).hostname or ""
    except ValueError:
        return ""


@contextlib.contextmanager
def preferred_origin(host: str, address: str) -> Iterator[None]:
    """Resolve one hostname to one address, for the life of this block.

    Scoped to the process and to the block rather than written into
    ``/etc/hosts``, because a pin has no way back: when an origin stopped
    completing handshakes for two hours, a hosts entry would have been a
    two-hour outage. The hostname is untouched, so SNI, the Host header, the
    certificate and the gateway route are identical to the public path; only
    the hop through the tunnel is skipped. Every other host falls through to
    the real resolver.
    """
    # The resolver is process-wide, so the override is taken one block at a
    # time: two overlapping blocks would otherwise restore each other's
    # wrapper and leave one installed for good.
    with _RESOLVER_LOCK:
        real = socket.getaddrinfo

        def resolve(node: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
            target = address if node == host else node
            return real(target, port, *args, **kwargs)

        socket.getaddrinfo = resolve  # type: ignore[assignment]
        try:
            yield
        finally:
            socket.getaddrinfo = real


class OriginPreference:
    """Try the hub through one address first, then the public path.

    A LAN origin answers in a fraction of the tunnel's time but is
    intermittent, and a failed attempt costs its whole handshake timeout
    before the fallback begins. So the short path gets its own, shorter
    handshake budget, and after a failure it is left alone for
    ``cooldown_seconds``. It is an optimisation, never a dependency: it once
    accepted the socket and sent no HELLO for two hours while the long way
    round answered in two seconds.
    """

    def __init__(
        self,
        address: str,
        *,
        handshake_seconds: float = 1.5,
        cooldown_seconds: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        for value in (handshake_seconds, cooldown_seconds):
            if not math.isfinite(value) or value <= 0:
                raise ValueError("origin budgets must be finite and positive")
        self._connect_lock = threading.Lock()
        self._retired: Any = None
        # close() was called while a dial held the lock: that dial's thread
        # tries the retirement again when it is done.
        self._retire_again = False
        self.address = str(address or "").strip()
        self.handshake_seconds = handshake_seconds
        self.cooldown_seconds = cooldown_seconds
        self._clock = clock
        self._quiet_until = 0.0

    @property
    def cooling_down(self) -> bool:
        return self._clock() < self._quiet_until

    def connect(
        self,
        build: Callable[[float | None], Any],
        *,
        host: str,
        connect_timeout: float,
        handshake_seconds: float | None = None,
    ) -> Any:
        """A connected client: through the preferred address when it is worth
        trying, through the public path otherwise.

        ``build(handshake_seconds)`` returns an unconnected client.
        """
        with self._connect_lock:
            try:
                return self._connect(build, host, connect_timeout, handshake_seconds)
            finally:
                if self._retire_again:
                    self._retire_again = False
                    try:
                        self._cleanup()
                    except Exception:
                        log.warning("a hub client that failed to close is still held", exc_info=True)

    def _connect(
        self,
        build: Callable[[float | None], Any],
        host: str,
        connect_timeout: float,
        handshake_seconds: float | None,
    ) -> Any:
        self._cleanup()
        if not self.address or not host or self.cooling_down:
            return self._dial(build, handshake_seconds, connect_timeout)
        started = self._clock()
        try:
            with preferred_origin(host, self.address):
                client = self._dial(build, self.handshake_seconds, connect_timeout)
        except Exception as error:
            # Failed retirement still owns a transport. Do not open a
            # replacement until close succeeds, including on the next call.
            if self._retired is not None:
                raise
            self._quiet_until = self._clock() + self.cooldown_seconds
            log.warning(
                "hub origin %s did not answer (%s); falling back to DNS for %ds",
                self.address, type(error).__name__, int(self.cooldown_seconds),
            )
            return self._dial(build, handshake_seconds, connect_timeout)
        self._quiet_until = 0.0
        log.info("hub via %s in %dms", self.address, int((self._clock() - started) * 1000))
        return client

    def _dial(self, build: Callable[[float | None], Any], handshake: float | None, timeout: float) -> Any:
        client = build(handshake)
        try:
            client.connect(timeout=timeout)
            return client
        except BaseException:
            self._retired = client
            self._cleanup()
            raise

    def _cleanup(self) -> None:
        if self._retired is not None:
            self._retired.close()
            self._retired = None

    def close(self) -> None:
        """Retry retirement of a failed attempt; successful clients belong to the caller.

        Never waits for a dial that is under way.
        """
        if not self._connect_lock.acquire(blocking=False):
            # A dial is under way. It retires its own failed attempt and, once
            # it is over, tries again for one whose close failed.
            self._retire_again = True
            return
        try:
            self._cleanup()
        finally:
            self._connect_lock.release()
