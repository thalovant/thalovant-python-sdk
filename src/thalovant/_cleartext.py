"""Which hub links may run without TLS, and what is said when one may not.

A WebSocket link carries the hub access key in its URL query
(``?authorization=base64(<useragent>:<access key>)``), so over ``ws://``
anyone on the path reads it. The rule every Thalovant SDK keeps, written
down in ``docs/cleartext-and-tls.md``:

- ``ws://`` is dialled only when the host in the URL is loopback, or the
  caller passed ``allow_cleartext=True``;
- loopback is the name ``localhost``, an IPv4 literal in ``127.0.0.0/8``, or
  the IPv6 literal ``::1``, and nothing else. The host is read as written:
  no name is resolved, so a name that points at ``127.0.0.1`` is not
  loopback;
- the refusal names the scheme and the host only, never the key, the query
  or the rest of the URL.
"""

from __future__ import annotations

import ipaddress

from thalovant.errors import ThalovantConnectionError

__all__ = ["check_cleartext", "cleartext_refusal", "is_cleartext_refusal", "is_loopback_host"]

_LOOPBACK_V4 = ipaddress.IPv4Network("127.0.0.0/8")
_LOOPBACK_V6 = ipaddress.IPv6Address("::1")


def is_loopback_host(host: str | None) -> bool:
    """Whether *host*, as written in a URL, is this computer.

    True for ``localhost`` (any case), an IPv4 literal in ``127.0.0.0/8`` and
    the IPv6 literal ``::1``, with or without its brackets. False for
    everything else: other names (``a.localhost``, ``localhost.``), ``0.0.0.0``,
    short or numeric IPv4 spellings (``127.1``), an IPv4-mapped IPv6 address
    (``::ffff:127.0.0.1``), an address with a zone (``::1%lo``), no host.
    """
    if not host:
        return False
    name = host[1:-1] if host.startswith("[") and host.endswith("]") else host
    if name.lower() == "localhost":
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv4Address):
        return address in _LOOPBACK_V4
    return address == _LOOPBACK_V6


def _shown_host(host: str | None) -> str:
    """*host* for an error message: printable, an IPv6 literal in brackets."""
    name = "".join(ch for ch in (host or "") if ch.isprintable()).strip("[]")
    if not name:
        return "a URL with no host"
    return f"[{name}]" if ":" in name else name


def cleartext_refusal(scheme: str, host: str | None) -> ThalovantConnectionError:
    """The error for a *scheme* link to *host* that would send the access key in the clear.

    Built from the scheme and the host alone, so it cannot repeat the key,
    the query or a ``user:password@`` in the URL.
    """
    error = ThalovantConnectionError(
        f"Refusing {scheme}:// to {_shown_host(host)}: the access key would travel unencrypted. "
        f"Use {scheme}s://, or pass allow_cleartext=True if you trust this network."
    )
    error.__dict__["_thalovant_cleartext"] = True
    return error


def is_cleartext_refusal(error: BaseException) -> bool:
    """Whether *error* is this refusal: nothing was dialled, and a retry would say the same."""
    return bool(getattr(error, "_thalovant_cleartext", False))


def check_cleartext(scheme: str, host: str | None, *, allow_cleartext: bool = False) -> None:
    """Raise :class:`ThalovantConnectionError` unless a cleartext *scheme* link to *host* may be dialled.

    It may when *host* is loopback (:func:`is_loopback_host`) or the caller
    opted in with *allow_cleartext*. Call it only for a scheme without TLS.
    """
    if allow_cleartext or is_loopback_host(host):
        return
    raise cleartext_refusal(scheme, host)
