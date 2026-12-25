# Porting: one deadline and one recovery window for a question

Limits first:

- Closing a link that died under a question already sent is not counted in the
  question's timeout.
- A message whose writing has begun is not withdrawn. The link is retired when
  the time runs out, so the rest of a message of several frames may not go out.
- Nothing here lets a question be sent twice.

## What to match

1. **An explicit timeout covers the whole call.** It starts when the session's
   `ask` is called and covers the wait for the session's lock, connecting, the
   wait for the send lock, sending and collecting. The default (no timeout
   given) is counted the same way and keeps its 45 s recovery extension.
2. **One recovery window.** It opens at the first failure and ends 6 s later,
   or at the caller's deadline if that is sooner. A session that hands the
   question to its client hands over the same absolute end. A client that hands
   a failure back says how much of the window is left. Closing the old link is
   inside the window; past its end it goes on in the background.
3. **The time is asked again under the send lock**, before the message is
   sealed (sealing uses up a nonce) and so before its first byte. The limit is
   the window's end if a window is open, else the deadline.
4. **A question that runs out of time, or is given up, in line for the send
   lock** is withdrawn: never written, and the link is left alone. The session
   keeps the client. Python raises its timeout error at the deadline, and its
   connection error when only the window ended.
   Only a wait for the send lock is spared. Time that runs out while connecting
   still ends that connection attempt.
5. **A session retries a question its client says it never wrote**, when the
   link may come back and the window is still open: the first time at once, then
   with the usual pauses. A question with a byte written is never retried.
6. **An older wait does not take back newer proof.** When a whole window ends
   without a link, the next question fails at once, unless a link came up after
   that window opened.
7. **A dead link found before the question is asked** is closed by the dial, so
   that a slow close is waited for no longer than the question has.
8. **Redaction**: U+0000 to U+0020 before a URL do not hide its userinfo. They
   may stay in the output. Every string in a hub or client map goes through the
   same function as an endpoint. The printed form (`repr`, `toString`,
   `Debug`, `description`) of the create result and of the selected endpoint
   shows no userinfo either, and still leaves `client` out.
9. **The identity's port** is the first of `default_port`, `defaultPort`,
   `port`, `hub_http_port` that is not null or an empty string.

## Tests to carry over

`tests/test_question_deadlines.py`, the control-character cases in
`tests/test_identity.py`, and
`test_an_empty_port_does_not_hide_the_port_under_another_name`. For the send lock,
hold the lock in the test, ask with a short timeout, release it, and check that
the hub got nothing, that the connection is the same one, and that the next
question is answered.
