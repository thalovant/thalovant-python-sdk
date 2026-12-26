# Porting: a session follows a sleep and a new network

Limits first:

- It works while the session's keep-up loop runs (`AsyncHubSession.run()` in Python, `run` elsewhere). A session nobody runs is not watched, nor is Python's `HubSession`, which has no loop of its own.
- A sleep shorter than 20 seconds on the same network is not noticed. In Python and Rust the link's own ping still finds a dead link.
- Another address counts as another network. A computer that renews its temporary IPv6 address, or a VPN that changes one of the two addresses, gets a new link once. So does one whose clock is put forward by more than 20 seconds. A VPN that leaves both addresses alone is not noticed.
- A question already sent when the computer moves is left to its own timeout. It is never sent again.

## Why

A link does not survive a sleep or a change of network, but nothing says so. Python and Rust waited for their ping to go unanswered, about 30 seconds. Node, Go and .NET send no ping that needs an answer: they held the dead link until a question failed on it, or until the system gave it up, minutes later. Nothing the hub said arrived meanwhile.

## What to match

1. **Look every 2 seconds** at the two addresses the computer goes out from: open a UDP socket, connect it to `192.0.2.1:9` (IPv4) and `[2001:db8::1]:9` (IPv6), read its local address, close it. Connecting a UDP socket sends nothing. A failure means "no address", never an error.
2. **A look that took more than 20 seconds by the wall clock was a sleep.** Not the monotonic clock: it can stop during a sleep.
3. **After a sleep every timer is due at once.** The probe, the end of a wait or a dropped link can end the wait before the look does. So each time the wait ends, for whatever reason, ask whether the look under way began more than 20 seconds ago.
4. **With a link held:** drop it and dial at once. Once per move. Not while a question is under way: wait until the last one is over, then replace the link, unless it was replaced meanwhile.
5. **With no link:** end the wait of the retry ladder, dial at once and start the ladder at its first step again. The refusal clock goes on: a refusal is the hub's own word, wherever the computer is.
6. **Take the present network as the starting point just before each dial**, so that a change while dialling is seen afterwards. An SDK with no ping must not lose a sleep during the dial either: it keeps looking every 2 seconds while it dials. It does not time the dial as a whole, or a dial of over 20 seconds would pass for a sleep. In Python and Rust the ping finds that one.
7. **The old link does not hold up the new one.** On a dead network its closing handshake is never answered: bound it, or finish it in the background.
8. **`close()` still ends the loop at once**, and no timer or task outlives it.
9. **A reply does not wait for a question.** What the hub asks during a question can be part of its answer. If the session lets one call through at a time, `reply` goes out on the present link beside it. A reply that fails does not drop a link a question is using.

The look and the clock are given to the watcher from outside, so that tests can move the computer. That entry point is not public.

## Tests to have

- another address replaces the link once, well before the next probe, and the old client is closed;
- a sleep is seen when the probe ends the wait first;
- a link is not taken from under a question, and is replaced after it;
- a link that has gone silent does not delay the new one;
- a reply goes out while a question waits;
- with no link, a move dials at once, and the ladder starts again at its first step while the refusal clock goes on;
- looking up the addresses never fails.

## Python

`src/thalovant/_moves.py` (`Moves`, `own_addresses`), `src/thalovant/session.py` (`AsyncHubSession._run_watching`, `_first_of`, `_under_way`, `LinkSupervisor.moved`), `tests/test_moves.py`. Rust has had it since 0.19.22 (`src/moves.rs`).
