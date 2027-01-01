# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Minimal protobuf wire-format encoders shared across telemetry and trajectory tests."""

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


def pb_varint_field(field_num: int, val: int) -> bytes:
    """Alias for `pb_varint` matching `tests/trajectory/test_fleet_tokens.py` naming."""
    return pb_varint(field_num, val)


def pb_ld(field_num: int, data: bytes) -> bytes:
    """Encode a length-delimited protobuf field (wire type 2)."""
    return encode_varint((field_num << 3) | 2) + encode_varint(len(data)) + data


def pb_string(field_num: int, value: str) -> bytes:
    """Encode a UTF-8 string as a length-delimited protobuf field (wire type 2)."""
    return pb_ld(field_num, value.encode("utf-8"))


def build_gen_blob(
    *,
    inp: int,
    cache: int = 0,
    out: int = 0,
    thought: int = 0,
    model_slug: str = "gemini-4-hydrogen",
    tb_groups: tuple[tuple[int, int], ...] = (),
    tb_total: int = 0,
) -> bytes:
    """Build a synthetic `gen_metadata.data` protobuf blob matching Antigravity wire layout."""
    usage_msg = (
        pb_varint(2, inp)
        + (pb_varint(5, cache) if cache > 0 else b"")
        + (pb_varint(9, thought) if thought > 0 else b"")
        + (pb_varint(10, out) if out > 0 else b"")
    )
    f1 = pb_ld(4, usage_msg) + pb_string(19, model_slug)
    blob = pb_ld(1, f1)
    if tb_groups or tb_total > 0:
        tb_inner = pb_varint(2, tb_total) if tb_total > 0 else b""
        for ttype, num_tok in tb_groups:
            grp = pb_varint(2, ttype) + pb_varint(4, num_tok)
            tb_inner += pb_ld(1, grp)
        cwm = pb_ld(3, tb_inner)
        blob += pb_ld(10, cwm)
    return blob


def build_step_ts_blob(epoch_sec: int) -> bytes:
    """Build a synthetic `steps.metadata` protobuf timestamp blob."""
    return pb_ld(1, pb_varint(1, epoch_sec))


__all__ = [
    "build_gen_blob",
    "build_step_ts_blob",
    "encode_varint",
    "pb_ld",
    "pb_string",
    "pb_varint",
    "pb_varint_field",
]
