# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Minimal protobuf wire-format encoders shared across telemetry tests."""

from __future__ import annotations


def encode_varint(val: int) -> bytes:
    """Encode a non-negative integer as an unsigned protobuf base-128 varint."""
    out = bytearray()
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def pb_varint(field_num: int, val: int) -> bytes:
    """Encode a protobuf varint field (wire type 0)."""
    return encode_varint((field_num << 3) | 0) + encode_varint(val)
