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
- No whitespace or control characters. The value is written into
  config.env as one ``KEY=value`` line; a line break in it would start
  another setting.

The hostname is taken from a parsed URL, never from a string prefix.
"""

from __future__ import annotations

import ipaddress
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
    if scheme == "http" and not _clear_text_allowed(host):
        return ("must use https://; http:// is only for a server on this "
                "computer (localhost) or an address on your own network")
    return None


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
