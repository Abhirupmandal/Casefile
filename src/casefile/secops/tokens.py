"""
Credential digest helpers for operators.

Production bearer tokens may be stored as ``sha256:`` digests so a leaked
configuration exposes no usable credential. These helpers wrap the primitives in
:mod:`casefile.api.security` with the operational guard rail that matters most in
practice: refusing to digest a token short enough to be guessed.
"""

from __future__ import annotations

from casefile.api.security import digest_token, tokens_equal

MIN_TOKEN_LENGTH = 16


def digest_credential(token: str) -> str:
    """Return the ``sha256:<hex>`` digest to place in configuration.

    Raises:
        ValueError: when the token is empty or shorter than
            :data:`MIN_TOKEN_LENGTH`, which is too weak to protect anything.
    """
    if len(token) < MIN_TOKEN_LENGTH:
        raise ValueError(
            f"token must be at least {MIN_TOKEN_LENGTH} characters; " "generate one with a CSPRNG"
        )
    return digest_token(token)


def verify_credential(token: str, stored: str) -> bool:
    """Constant-time check that ``token`` matches a stored token or digest."""
    return tokens_equal(token, stored)
