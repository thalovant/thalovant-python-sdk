"""The HTTP client the SDK owns: its session, its trust store, its limits.

A caller may hand in its own ``aiohttp.ClientSession`` (Home Assistant does);
it is used as given and never closed. When the SDK makes its own:

- **Trust** follows the order requests used, so nothing that verified before
  stops verifying: ``REQUESTS_CA_BUNDLE``, ``CURL_CA_BUNDLE`` and
  ``SSL_CERT_FILE`` first, then certifi's bundle when certifi is installed,
  then the system store.
- **A private CA** for one hub connection is ``ca_file``
  (:func:`ca_file_context`), on the SDK's session or the caller's: it needs
  no environment variable and leaves every other connection alone.
- **Resolution** goes through ``socket.getaddrinfo`` on a worker thread with
  no DNS cache, so ``thalovant.session.preferred_origin`` -- a scoped override
  of that function -- still decides where a hub is dialled.
"""

from __future__ import annotations

import os
import ssl
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from thalovant._cleartext import is_loopback_host

if TYPE_CHECKING:  # pragma: no cover - typing only
    import aiohttp

__all__ = ["ca_file_context", "checked_ca_file", "client_ssl", "new_session", "proxy_for"]


@lru_cache(maxsize=4)
def _verified_context(bundle: str | None) -> ssl.SSLContext:
    if bundle:
        return ssl.create_default_context(
            cafile=bundle if os.path.isfile(bundle) else None,
            capath=bundle if os.path.isdir(bundle) else None,
        )
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


def client_ssl(*, self_signed: bool = False) -> ssl.SSLContext | bool:
    """What to pass as ``ssl=`` for one request or socket."""
    if self_signed:
        return False
    bundle = next(
        (
            value
            for value in (
                os.environ.get("REQUESTS_CA_BUNDLE"),
                os.environ.get("CURL_CA_BUNDLE"),
                os.environ.get("SSL_CERT_FILE"),
            )
            if value
        ),
        None,
    )
    return _verified_context(bundle)


def checked_ca_file(ca_file: str | os.PathLike[str] | None) -> str | None:
    """*ca_file* as a path, or ``None`` when it was not given.

    An empty or blank one raises ``ValueError``: it is a setting somebody
    meant to fill in, such as an empty environment variable, and ``ssl``
    reads an empty path as "trust the system's authorities".
    """
    if ca_file is None:
        return None
    path = os.fspath(ca_file)
    if not path.strip():
        raise ValueError("ca_file is empty: give the path of a PEM bundle, or leave it out.")
    return path


def ca_file_context(ca_file: str) -> ssl.SSLContext:
    """A context that trusts only the CA certificates in *ca_file*, a PEM bundle.

    For a hub whose certificate a private CA signed: the chain and the host
    name are checked as usual, against that file alone, not the public
    authorities. Reads the file, so call it off the event loop. A file that
    is missing or holds no certificate raises ``OSError`` (``ssl.SSLError``
    is one), and an empty path ``ValueError``; nothing falls back to another
    trust store.
    """
    return ssl.create_default_context(cafile=checked_ca_file(ca_file))


def new_session(*, tls: ssl.SSLContext | bool | None = None, **kwargs: Any) -> aiohttp.ClientSession:
    """An SDK-owned session. Call from inside the loop that will use it.

    *tls* is its connector's ``ssl=``. Without it the session trusts
    :func:`client_ssl`, which is then read here if nothing read it before.
    """
    import aiohttp

    connector = aiohttp.TCPConnector(
        resolver=aiohttp.ThreadedResolver(),
        use_dns_cache=False,
        ssl=client_ssl() if tls is None else tls,
    )
    return aiohttp.ClientSession(connector=connector, **kwargs)


def proxy_for(url: str) -> str | None:
    """The proxy the environment names for *url*, the way requests found it.

    ``HTTPS_PROXY``, ``HTTP_PROXY``, ``ALL_PROXY`` and ``NO_PROXY``; a
    WebSocket follows its HTTP scheme. Credentials in ``.netrc`` are never
    read, unlike aiohttp's own ``trust_env``.

    ``None`` for a ``ws://`` or ``http://`` URL to this computer, whatever
    the environment says: such a link is allowed without TLS because the key
    in it does not leave the machine, and a proxy would be handed it in the
    clear. The host is judged as :func:`thalovant._cleartext.is_loopback_host`
    judges it for the refusal.
    """
    import urllib.request
    from urllib.parse import urlsplit

    parsed = urlsplit(url)
    if parsed.scheme in {"ws", "http"} and is_loopback_host(parsed.hostname):
        return None
    scheme = {"wss": "https", "ws": "http"}.get(parsed.scheme, parsed.scheme)
    proxies = urllib.request.getproxies_environment()
    if not proxies:
        return None
    try:
        if urllib.request.proxy_bypass(parsed.hostname or ""):
            return None
    except Exception:  # noqa: BLE001 - a malformed NO_PROXY is no reason to fail
        pass
    return proxies.get(scheme) or proxies.get("all") or None
