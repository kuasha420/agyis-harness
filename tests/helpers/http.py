# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared fake HTTP response helper for mocked urllib unit tests."""

from __future__ import annotations


class FakeHttpResponse:
    """Minimal HTTP response context manager for mocked urllib.request.urlopen."""

    def __init__(self, body: bytes, status: int = 200) -> None:
        self._body = body
        self.status = status

    def __enter__(self) -> "FakeHttpResponse":
        return self

    def __exit__(self, *args: object) -> bool:
        return False

    def read(self, n: int = -1) -> bytes:
        return self._body if n < 0 else self._body[:n]
