"""Whether two spellings name the same client.

A client's settings are kept under its name in lower case, its meetings and
documents under the name as it was typed. Compared as they are, a caller
with the one found nothing of the other: every client with a capital letter
had no documents.
"""

from __future__ import annotations


def client_key(name: str | None) -> str:
    return " ".join((name or "").split()).casefold()


def same_client(a: str | None, b: str | None) -> bool:
    return client_key(a) == client_key(b)
