"""HMAC-derived secrets: customer confirmation tokens and signed upload URLs.

A confirmation token is HMAC-SHA256(key, "delivery-confirmation:" + token row id): 256 bits,
unguessable without the key. Only its SHA-256 hash is stored, so a database copy alone
cannot open a link; the worker re-derives the token from the row id when it sends the
WhatsApp message, so the raw token is never written to the database or the outbox.
"""

from __future__ import annotations

import base64
import hashlib
import hmac


def derive(key: bytes, purpose: str, message: str) -> str:
    digest = hmac.new(key, f"{purpose}:{message}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def verify(key: bytes, purpose: str, message: str, signature: str) -> bool:
    return hmac.compare_digest(derive(key, purpose, message), signature)
