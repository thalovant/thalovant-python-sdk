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

from thalovant.errors import ThalovantCleartextRefusedError

__all__ = ["check_cleartext", "cleartext_refusal", "is_loopback_host"]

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


def cleartext_refusal(scheme: str, host: str | None) -> ThalovantCleartextRefusedError:
    """The error for a *scheme* link to *host* that would send the access key in the clear.

    Built from the scheme and the host alone, so it cannot repeat the key,
    the query or a ``user:password@`` in the URL. An IPv6 address is shown
    without brackets, as in every SDK.
    """
    name = "".join(ch for ch in (host or "") if ch.isprintable()).strip("[]")
    return ThalovantCleartextRefusedError(
        f"Refusing {scheme}:// to {name or 'a URL with no host'}: the access key would travel unencrypted. "
        f"Use {scheme}s://, or pass allow_cleartext=True if you trust this network.",
        host=name,
    )


def check_cleartext(scheme: str, host: str | None, *, allow_cleartext: bool = False) -> None:
    """Raise :class:`ThalovantCleartextRefusedError` unless *host* may be dialled over *scheme*, which has no TLS.

    It may when *host* is loopback (:func:`is_loopback_host`) or the caller
    opted in with *allow_cleartext*. Call it only for a scheme without TLS.
    """
    if allow_cleartext or is_loopback_host(host):
        return
    raise cleartext_refusal(scheme, host)
