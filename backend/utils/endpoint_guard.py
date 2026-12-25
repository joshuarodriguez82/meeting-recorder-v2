"""
What a base URL for an OpenAI-compatible endpoint may be.

The base URL decides where transcript text and a stored API key are
sent, so it is checked when it is saved and again before the model-list
route contacts a candidate the UI has not saved yet.

The rules:

- ``https://`` to any host.
- ``http://`` only to this machine (``localhost``, ``127.0.0.0/8``,
  ``::1``) or to an address on the user's own network (the private
  and unique-local ranges). Local model servers such as Ollama, LM
  Studio and vLLM speak plain HTTP, on this machine or on another box
  in the same network. Link-local addresses are NOT included:
  ``169.254.169.254`` is the instance-metadata address on every large
  cloud and answers plain HTTP with credentials, and nobody runs a
  model server on an address they did not assign. A host NAME over
  ``http://`` is
  refused unless it is ``localhost``: a name cannot be told apart from a
  public host without resolving it, and ``localhost.example.com`` is not
  localhost.
- No credentials in the URL (``user:pass@host``). Besides putting a
  secret in config.env and in logs, the userinfo form is how
  ``http://localhost@other-host/`` passes a prefix check.
- No ``?query`` or ``#fragment``. Paths such as ``/models`` are added to
  the end of the value, and would land inside it.
- No whitespace or control characters. The value is written into
  config.env as one ``KEY=value`` line; a line break in it would start
  another setting.

The hostname is taken from a parsed URL, never from a string prefix.

A checked URL is requested through ``open_without_redirect``: the answer
to it may not name another place to send the same headers and text to.
"""

from __future__ import annotations

import ipaddress
import urllib.request
from typing import Optional
from urllib.parse import SplitResult, urlsplit

#: Networks plain HTTP may reach: this machine and the user's own network.
_CLEAR_TEXT_NETWORKS = tuple(ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
    "::1/128", "fc00::/7",
))

_DEFAULT_PORTS = {"http": 80, "https": 443}


def _parse(url: str) -> Optional[SplitResult]:
    """The parsed URL, or None when it does not parse (including a
    port that is not a number)."""
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - raises ValueError on a bad port
    except ValueError:
        return None
    return parts


def _clear_text_allowed(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    mapped = getattr(addr, "ipv4_mapped", None)
    if mapped is not None:
        addr = mapped
    return any(addr in net for net in _CLEAR_TEXT_NETWORKS
               if net.version == addr.version)


def llm_base_url_error(url: str) -> Optional[str]:
    """Why ``url`` may not be used as a base URL, phrased to follow the
    field's name ("... Base URL must start with https://"), or None
    when it may. An empty value means "not set" and is allowed."""
    if not url:
        return None
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        return "must not contain spaces or line breaks"
    parts = _parse(url)
    if parts is None:
        return "is not a valid URL"
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS:
        return "must start with https:// (or http:// for a local server)"
    host = (parts.hostname or "").lower()
    if not host:
        return "must include a host name"
    if parts.username is not None or parts.password is not None:
        return "must not contain a user name or password"
    if "?" in url or "#" in url:
        return "must not contain ? or #"
    if scheme == "http" and not _clear_text_allowed(host):
        return ("must use https://; http:// is only for a server on this "
                "computer (localhost) or an address on your own network")
    return None


def is_local(url: str) -> bool:
    """True for a server on this machine or the user's own network, by
    its address or by a name only such a network gives out."""
    parts = _parse(url or "")
    host = ((parts.hostname if parts else "") or "").lower()
    if not host:
        return False
    if _clear_text_allowed(host):
        return True
    return ("." not in host and ":" not in host) or host.endswith(
        (".local", ".lan", ".internal", ".home.arpa"))


def is_host(url: str, host: str) -> bool:
    """True when ``url`` names exactly this host. The name standing
    somewhere in the URL is not enough."""
    parts = _parse(url or "")
    return parts is not None and (parts.hostname or "").lower() == host


def port_of(url: str) -> Optional[int]:
    parts = _parse(url or "")
    if parts is None:
        return None
    return parts.port or _DEFAULT_PORTS.get(parts.scheme.lower())


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The stdlib follows a 3xx and sends the request's own headers, keys
    and tokens included, to wherever it points. Returning None makes
    urllib raise the 3xx as an HTTPError instead."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def open_without_redirect(req: urllib.request.Request, timeout: float):
    """``urlopen`` for a request whose URL the caller has checked. A
    redirect raises ``urllib.error.HTTPError``. Built per call: an opener
    keeps the proxy settings it was made with, and a VPN changes them."""
    opener = urllib.request.build_opener(_NoRedirect())
    return opener.open(req, timeout=timeout)  # noqa: S310  # nosec B310  # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected


def same_origin(a: str, b: str) -> bool:
    """True when both URLs name the same scheme, host and port. A stored
    key belongs to the origin it was saved for and to no other."""
    pa, pb = _parse(a or ""), _parse(b or "")
    if pa is None or pb is None:
        return False
    sa, sb = pa.scheme.lower(), pb.scheme.lower()
    ha, hb = (pa.hostname or "").lower(), (pb.hostname or "").lower()
    if not ha or not hb or sa != sb or sa not in _DEFAULT_PORTS:
        return False
    return ha == hb and (pa.port or _DEFAULT_PORTS[sa]) == (
        pb.port or _DEFAULT_PORTS[sb])
