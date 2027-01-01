# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared synthetic binary, PCAP, and registry-isolation fixtures for `tests/re/`."""

from __future__ import annotations

import os
from pathlib import Path
import socket
import struct
import tempfile
import unittest


def isolate_registry(test_case: unittest.TestCase) -> Path:
    """Redirect `AGYIS_DIRTYROOM_REGISTRY` into an isolated temp dir for test hermeticity."""
    reg_td = tempfile.TemporaryDirectory()
    reg_path = Path(reg_td.name) / "agyis_dirtyrooms.json"
    orig_val = os.environ.get("AGYIS_DIRTYROOM_REGISTRY")
    os.environ["AGYIS_DIRTYROOM_REGISTRY"] = str(reg_path)

    def _restore() -> None:
        if orig_val is None:
            os.environ.pop("AGYIS_DIRTYROOM_REGISTRY", None)
        else:
            os.environ["AGYIS_DIRTYROOM_REGISTRY"] = orig_val
        reg_td.cleanup()

    test_case.addCleanup(_restore)
    return reg_path


_isolate_registry = isolate_registry


def build_elf64(
    text_bytes: bytes,
    rodata_bytes: bytes,
    *,
    text_va: int = 0x401000,
    rodata_va: int = 0x402000,
) -> bytes:
    """Build a minimal valid ELF64 (AMD64) binary with `.text` and `.rodata` sections."""
    shstrtab = b"\x00.text\x00.rodata\x00.shstrtab\x00"
    ehdr_size = 64
    text_off = ehdr_size
    rodata_off = text_off + len(text_bytes)
    shstr_off = rodata_off + len(rodata_bytes)
    shoff = shstr_off + len(shstrtab)
    ehdr = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01" + b"\x00" * 9,
        2,
        62,
        1,
        text_va,
        0,
        shoff,
        0,
        ehdr_size,
        0,
        0,
        64,
        4,
        3,
    )
    sh_null = struct.pack("<IIQQQQIIQQ", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    sh_text = struct.pack("<IIQQQQIIQQ", 1, 1, 0x6, text_va, text_off, len(text_bytes), 0, 0, 16, 0)
    sh_rodata = struct.pack("<IIQQQQIIQQ", 7, 1, 0x2, rodata_va, rodata_off, len(rodata_bytes), 0, 0, 8, 0)
    sh_shstr = struct.pack("<IIQQQQIIQQ", 15, 3, 0x0, 0, shstr_off, len(shstrtab), 0, 0, 1, 0)
    return ehdr + text_bytes + rodata_bytes + shstrtab + sh_null + sh_text + sh_rodata + sh_shstr


def build_pe32plus(
    text_bytes: bytes,
    rdata_bytes: bytes,
    *,
    image_base: int = 0x140000000,
) -> bytes:
    """Build a minimal valid PE32+ (AMD64) binary with `.text` (RVA 0x1000) and `.rdata` (RVA 0x2000)."""
    e_lfanew = 0x40
    mz = bytearray(e_lfanew)
    mz[0:2] = b"MZ"
    struct.pack_into("<I", mz, 0x3C, e_lfanew)

    pe_sig = b"PE\x00\x00"
    coff = struct.pack("<HHIIIHH", 0x8664, 2, 0, 0, 0, 240, 0x0022)
    opt = bytearray(240)
    struct.pack_into("<H", opt, 0, 0x020B)  # PE32+
    struct.pack_into("<Q", opt, 24, image_base)
    struct.pack_into("<I", opt, 32, 0x1000)  # SectionAlignment
    struct.pack_into("<I", opt, 36, 0x200)  # FileAlignment
    struct.pack_into("<I", opt, 56, 0x3000)  # SizeOfImage
    struct.pack_into("<I", opt, 60, 0x200)  # SizeOfHeaders
    struct.pack_into("<I", opt, 108, 16)  # NumberOfRvaAndSizes

    text_pad = text_bytes.ljust(max(0x200, ((len(text_bytes) + 0x1FF) // 0x200) * 0x200), b"\x00")
    rdata_pad = rdata_bytes.ljust(max(0x200, ((len(rdata_bytes) + 0x1FF) // 0x200) * 0x200), b"\x00")
    text_raw_off = 0x200
    rdata_raw_off = text_raw_off + len(text_pad)

    sec_text = struct.pack(
        "<8sIIIIIIHHI",
        b".text\x00\x00\x00",
        len(text_bytes),
        0x1000,
        len(text_pad),
        text_raw_off,
        0,
        0,
        0,
        0,
        0x60000020,
    )
    sec_rdata = struct.pack(
        "<8sIIIIIIHHI",
        b".rdata\x00\x00",
        len(rdata_bytes),
        0x2000,
        len(rdata_pad),
        rdata_raw_off,
        0,
        0,
        0,
        0,
        0x40000040,
    )

    headers = bytes(mz) + pe_sig + coff + bytes(opt) + sec_text + sec_rdata
    headers = headers.ljust(0x200, b"\x00")
    return headers + text_pad + rdata_pad


def make_synthetic_pcap(packets_spec: list[tuple[int, int, int, str, str, int, int, bytes]]) -> bytes:
    """Generate a valid minimal libpcap binary stream for hermetic RE testing."""
    hdr = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
    buf = bytearray(hdr)
    for ts_sec, ts_usec, proto_num, src_ip, dst_ip, s_port, d_port, payload in packets_spec:
        src_bytes = socket.inet_aton(src_ip)
        dst_bytes = socket.inet_aton(dst_ip)
        l4 = struct.pack(">HH", s_port, d_port) + b"\x00\x00\x00\x00"
        ip_payload = l4 + payload
        total_len = 20 + len(ip_payload)
        ip_hdr = struct.pack(
            "!BBHHHBBH4s4s",
            0x45,
            0,
            total_len,
            1234,
            0,
            64,
            proto_num,
            0,
            src_bytes,
            dst_bytes,
        )
        eth = b"\x00" * 12 + struct.pack(">H", 0x0800)
        frame = eth + ip_hdr + ip_payload
        pkt_hdr = struct.pack("<IIII", ts_sec, ts_usec, len(frame), len(frame))
        buf.extend(pkt_hdr)
        buf.extend(frame)
    return bytes(buf)


def rip_disp32(instr_va: int, instr_len: int, target_va: int) -> bytes:
    """Encode a signed 32-bit RIP-relative displacement."""
    return struct.pack("<i", target_va - (instr_va + instr_len))


__all__ = [
    "_isolate_registry",
    "build_elf64",
    "build_pe32plus",
    "isolate_registry",
    "make_synthetic_pcap",
    "rip_disp32",
]
