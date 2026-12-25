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
8. **Redaction** cuts `user:password@` and nothing else. Every other character
   stays, tabs and line breaks included. Every string in a hub or client map
   goes through the same function as an endpoint. The printed form (`repr`,
   `toString`, `Debug`, `description`) of the create result and of the selected
   endpoint shows no userinfo either, and still leaves `client` out.
   - Look for the userinfo in a copy without tab, CR and LF; cut it out of the
     original, from its first character up to and with the last `@` before the
     first `/`, `?` or `#` (also `\`, unless the scheme is followed by `//`).
   - U+0000 to U+0020 before the URL are skipped and kept.
   - `http`, `https`, `ws`, `wss`, `ftp`, `file`, in any case: any number of
     slashes or backslashes after the colon, none included.
   - Any other scheme: exactly two. With one, or with three or more, the `@` is
     in the path and the value stays as it is.
9. **The identity's port** is the first of `default_port`, `defaultPort`,
   `port`, `hub_http_port` that is not null, empty or whitespace. All blank or
   missing: 5679. The first one that is not blank must be a number, else the
   identity is refused.

### Redaction cases

`\t`, `\n`, `\r`, `\0` and `\f` are the control characters; `\\` is one backslash.

| Input | Output |
|---|---|
| `"\0https://user:pw@host"` | `"\0https://host"` |
| `"\0\fhttps:user:pw@host"` | `"\0\fhttps:host"` |
| `"\0//user:pw@host/x"` | `"\0//host/x"` |
| `"ht\ttps://user:pw@\nhost/a"` | `"ht\ttps://\nhost/a"` |
| `"ht\ttps:/user:p\nw@\r\nhost/a\nb"` | `"ht\ttps:/\r\nhost/a\nb"` |
| `"https://\tuser:pw@host"` | `"https://\thost"` |
| `"HTTPS://user:pw@Host/x?#"` | `"HTTPS://Host/x?#"` |
| `"https:user:pw@host"` | `"https:host"` |
| `"ws:/user:pw@host"` | `"ws:/host"` |
| `"https:///user:pw@host"` | `"https:///host"` |
| `"https:\\\\user:pw@host/a@b"` | `"https:\\\\host/a@b"` |
| `"https://user:pw@[::1/hive"` | `"https://[::1/hive"` |
| `"mqtts://user:pw@host:8883/a@b"` | `"mqtts://host:8883/a@b"` |
| `"mqtt:\\\\user:pw@host"` | `"mqtt:\\\\host"` |
| `"mqtt:/alice@example.com"` | unchanged |
| `"mqtt:///topic@name"` | unchanged |
| `"mqtt:alice@example.com"` | unchanged |
| `"https://host/a@b"` | unchanged |

### Port cases

| Identity fields | Port |
|---|---|
| `{"defaultPort": "", "port": 5681}` | 5681 |
| `{"default_port": "", "defaultPort": 5681}` | 5681 |
| `{"defaultPort": null, "port": 5681}` | 5681 |
| `{"defaultPort": "  ", "port": 5681}` | 5681 |
| `{"defaultPort": "  "}` | 5679 |
| `{"defaultPort": "nope", "port": 5681}` | refused |

## Tests to carry over

`tests/test_question_deadlines.py`, the redaction and port cases above
(`tests/test_identity.py`), and
`test_printing_a_bootstrap_result_shows_no_url_userinfo` (`tests/test_control.py`). For the send lock,
hold the lock in the test, ask with a short timeout, release it, and check that
the hub got nothing, that the connection is the same one, and that the next
question is answered.
