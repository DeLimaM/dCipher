"""Allowed lengths of a diagnostic request."""

from typing import NamedTuple


class LengthRule(NamedTuple):
    """Allowed request lengths for one service, service byte included."""

    min_len: int
    max_len: int
    odd_only: bool  # 0x22: service byte + whole 2-byte identifiers
    message: str
