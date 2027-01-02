# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for streaming pcap_diff v2 and immutable chmod 0444 capture vault."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import stat
import struct
import tempfile
import unittest
from contextlib import redirect_stdout

import pytest

from harness.re.pcap_diff import carve_fixture, diff_pcaps, execute_cmd_pcap_v2, iter_capture_frames
from harness.re.vault import (
    check_vault_mutation_guard,
    execute_cmd_capture,
    list_captures,
    register_capture,
    verify_captures,
)

pytestmark = pytest.mark.unit


def _eth_ipv4_udp(src_ip: str, dst_ip: str, src_port: int, dst_port: int, payload: bytes, *, vlan: int | None = None) -> bytes:
    udp_len = 8 + len(payload)
    udp = struct.pack(">HHHH", src_port, dst_port, udp_len, 0) + payload
    total_len = 20 + len(udp)
    ip = struct.pack(
        ">BBHHHBBH4s4s",
        0x45,
        0,
        total_len,
        1,
        0,
        64,
        17,
        0,
        socket.inet_aton(src_ip),
        socket.inet_aton(dst_ip),
    )
    eth_hdr = b"\xaa\xbb\xcc\xdd\xee\xff\x11\x22\x33\x44\x55\x66"
    if vlan is not None:
        return eth_hdr + struct.pack(">HH", 0x8100, vlan) + struct.pack(">H", 0x0800) + ip + udp
    return eth_hdr + struct.pack(">H", 0x0800) + ip + udp


def _eth_ipv6_tcp(src_ip: str, dst_ip: str, src_port: int, dst_port: int, payload: bytes) -> bytes:
    tcp = struct.pack(">HHIIBBHHH", src_port, dst_port, 100, 200, 0x50, 0x18, 65535, 0, 0) + payload
    ip6 = struct.pack(
        ">IHBB16s16s",
        0x60000000,
        len(tcp),
        6,
        64,
        socket.inet_pton(socket.AF_INET6, src_ip),
        socket.inet_pton(socket.AF_INET6, dst_ip),
    )
    return b"\x00" * 12 + struct.pack(">H", 0x86DD) + ip6 + tcp


def _build_pcap(frames: list[tuple[float, bytes]], *, link_type: int = 1, endian: str = "<", nano: bool = False) -> bytes:
    if nano:
        magic = b"\x4d\x3c\xb2\xa1" if endian == "<" else b"\xa1\xb2\x3c\x4d"
        ts_mul = 1_000_000_000
    else:
        magic = b"\xd4\xc3\xb2\xa1" if endian == "<" else b"\xa1\xb2\xc3\xd4"
        ts_mul = 1_000_000
    out = bytearray(magic + struct.pack(endian + "HHIIII", 2, 4, 0, 0, 65535, link_type))
    for ts, pkt in frames:
        sec = int(ts)
        sub = int(round((ts - sec) * ts_mul))
        out += struct.pack(endian + "IIII", sec, sub, len(pkt), len(pkt))
        out += pkt
    return bytes(out)


def _pad4(b: bytes) -> bytes:
    rem = len(b) % 4
    return b if rem == 0 else b + (b"\x00" * (4 - rem))


def _build_pcapng(
    epbs: list[tuple[int, bytes]],
    *,
    link_type: int = 1,
    ts_resol_opt: int = 9,  # 10^-9 ns
    spb_pkt: bytes | None = None,
    endian: str = "<",
) -> bytes:
    bom = b"\x4d\x3c\x2b\x1a" if endian == "<" else b"\x1a\x2b\x3c\x4d"
    # SHB: type(4) + len(4) + bom(4) + major(2) + minor(2) + sec_len(8) + len(4) = 28
    shb_body = bom + struct.pack(endian + "HHq", 1, 0, -1)
    shb_len = 12 + len(shb_body)
    shb = struct.pack(endian + "II", 0x0A0D0D0A, shb_len) + shb_body + struct.pack(endian + "I", shb_len)

    # IDB with option 9 (if_tsresol) and option 0 (end)
    opts = struct.pack(endian + "HH", 9, 1) + _pad4(bytes([ts_resol_opt])) + struct.pack(endian + "HH", 0, 0)
    idb_body = struct.pack(endian + "HHI", link_type, 0, 65535) + opts
    idb_len = 12 + len(idb_body)
    idb = struct.pack(endian + "II", 0x00000001, idb_len) + idb_body + struct.pack(endian + "I", idb_len)

    buf = bytearray(shb + idb)
    for ts_ticks, pkt in epbs:
        ts_hi = (ts_ticks >> 32) & 0xFFFFFFFF
        ts_lo = ts_ticks & 0xFFFFFFFF
        body = struct.pack(endian + "IIIII", 0, ts_hi, ts_lo, len(pkt), len(pkt)) + _pad4(pkt)
        blen = 12 + len(body)
        buf += struct.pack(endian + "II", 0x00000006, blen) + body + struct.pack(endian + "I", blen)

    if spb_pkt is not None:
        body = struct.pack(endian + "I", len(spb_pkt)) + _pad4(spb_pkt)
        blen = 12 + len(body)
        buf += struct.pack(endian + "II", 0x00000003, blen) + body + struct.pack(endian + "I", blen)
    return bytes(buf)


class TestPcapDiffAndVault(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.dirtyroom = self.root / ".dirtyroom"
        (self.dirtyroom / "pcaps").mkdir(parents=True, exist_ok=True)
        self.prev_env = os.environ.get("AGYIS_DIRTYROOM")
        os.environ["AGYIS_DIRTYROOM"] = str(self.dirtyroom)

    def tearDown(self) -> None:
        if self.prev_env is None:
            os.environ.pop("AGYIS_DIRTYROOM", None)
        else:
            os.environ["AGYIS_DIRTYROOM"] = self.prev_env
        # Restore write permissions so TemporaryDirectory cleanup never fails on 0444 vault files.
        vault_dir = self.dirtyroom / "pcaps" / "vault"
        if vault_dir.is_dir():
            for child in vault_dir.iterdir():
                try:
                    os.chmod(child, 0o644)
                except OSError:
                    pass
        self._td.cleanup()

    def test_classic_pcap_le_be_ns_and_vlan_and_link_types(self) -> None:
        p1 = _eth_ipv4_udp("10.0.0.1", "10.0.0.2", 50000, 7777, b"\x01\x02hello", vlan=100)
        p2 = _eth_ipv6_tcp("2001:db8::1", "2001:db8::2", 40000, 8080, b"\x05\x06world!")
        pcap_le = self.root / "le.pcap"
        pcap_le.write_bytes(_build_pcap([(100.0, p1), (100.5, p2)], endian="<", nano=False))

        frames = list(iter_capture_frames(pcap_le))
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[0]["proto"], "UDP")
        self.assertEqual(frames[0]["dst_port"], 7777)
        self.assertEqual(frames[0]["l4_payload"], b"\x01\x02hello")
        self.assertEqual(frames[0]["l4_payload_len"], 7)
        self.assertAlmostEqual(frames[0]["rel_time"], 0.0, places=5)
        self.assertEqual(frames[1]["proto"], "TCP")
        self.assertEqual(frames[1]["src_ip"], "2001:db8::1")
        self.assertEqual(frames[1]["l4_payload"], b"\x05\x06world!")
        self.assertAlmostEqual(frames[1]["rel_time"], 0.5, places=5)

        pcap_be_ns = self.root / "be_ns.pcap"
        pcap_be_ns.write_bytes(_build_pcap([(10.0, p1), (10.25, p2)], endian=">", nano=True))
        frames_be = list(iter_capture_frames(pcap_be_ns))
        self.assertEqual(len(frames_be), 2)
        self.assertAlmostEqual(frames_be[1]["rel_time"], 0.25, places=6)

        # SLL (113), SLL2 (276), Loopback (0), Raw IP (101)
        ip_udp = p1[18:]  # strip 14B eth + 4B vlan
        sll_pkt = b"\x00" * 14 + struct.pack(">H", 0x0800) + ip_udp
        sll2_pkt = struct.pack(">H", 0x0800) + b"\x00" * 18 + ip_udp
        loop_pkt = struct.pack("<I", 2) + ip_udp
        for name, ltype, pkt in [
            ("sll.pcap", 113, sll_pkt),
            ("sll2.pcap", 276, sll2_pkt),
            ("loop.pcap", 0, loop_pkt),
            ("raw.pcap", 101, ip_udp),
        ]:
            fp = self.root / name
            fp.write_bytes(_build_pcap([(1.0, pkt)], link_type=ltype))
            got = list(iter_capture_frames(fp))
            self.assertEqual(len(got), 1, msg=name)
            self.assertEqual(got[0]["l4_payload"], b"\x01\x02hello", msg=name)

    def test_pcapng_epb_spb_tsresol_and_filters(self) -> None:
        c2s_1 = _eth_ipv4_udp("10.0.0.1", "10.0.0.2", 51000, 7777, b"\x01\x00\xde\xad\xbe\xef")
        s2c_1 = _eth_ipv4_udp("10.0.0.2", "10.0.0.1", 7777, 51000, b"\x02\x00ok")
        c2s_2 = _eth_ipv6_tcp("::1", "::1", 51000, 9000, b"\x03\x00longpayload")
        spb = _eth_ipv4_udp("10.0.0.1", "10.0.0.2", 51000, 7777, b"\x04\x00spb")

        ng_path = self.root / "stream.pcapng"
        ng_path.write_bytes(
            _build_pcapng(
                [(1_000_000_000, c2s_1), (2_500_000_000, s2c_1), (5_000_000_000, c2s_2)],
                ts_resol_opt=9,
                spb_pkt=spb,
            )
        )

        all_frames = list(iter_capture_frames(ng_path))
        self.assertEqual(len(all_frames), 4)
        self.assertAlmostEqual(all_frames[1]["rel_time"], 1.5, places=6)
        self.assertEqual(all_frames[3]["l4_payload"], b"\x04\x00spb")

        # Time filter (rel_time 1.0..3.5 matches only frame 2 at +1.5s; frame 3 is at +4.0s)
        t_filt = list(iter_capture_frames(ng_path, time_range="1.0..3.5"))
        self.assertEqual([f["frame_number"] for f in t_filt], [2])

        # Port filter
        p_filt = list(iter_capture_frames(ng_path, ports="9000"))
        self.assertEqual([f["frame_number"] for f in p_filt], [3])

        # Channel filters: proto, c2s, s2c, 0xNN
        self.assertEqual([f["frame_number"] for f in iter_capture_frames(ng_path, channel="tcp")], [3])
        self.assertEqual([f["frame_number"] for f in iter_capture_frames(ng_path, channel="s2c")], [2])
        self.assertEqual([f["frame_number"] for f in iter_capture_frames(ng_path, channel="0x01")], [1])
        self.assertEqual([f["frame_number"] for f in iter_capture_frames(ng_path, channel="c2s", limit=1)], [1])

        # Compound filter expression with && / and
        f_filt = list(
            iter_capture_frames(
                ng_path,
                filter_expr="proto==udp && port==7777 and src==10.0.0.1 && dst==10.0.0.2 && len>=5 && len<=8 && hex:dead beef",
            )
        )
        self.assertEqual([f["frame_number"] for f in f_filt], [1])

    def test_carve_fixture_and_provenance(self) -> None:
        p1 = _eth_ipv4_udp("10.0.0.1", "10.0.0.2", 50000, 7777, b"\x01\x02\x03\x04")
        p2 = _eth_ipv4_udp("10.0.0.2", "10.0.0.1", 7777, 50000, b"\x05\x06\x07\x08")
        pcap = self.root / "login.pcap"
        pcap.write_bytes(_build_pcap([(1.0, p1), (2.0, p2)]))

        out_bin = self.root / "handshake.bin"
        prov = carve_fixture(pcap, out_bin, frame=1, ports="7777")
        prov_path = out_bin.with_suffix(".provenance.json")
        self.assertTrue(out_bin.is_file())
        self.assertTrue(prov_path.is_file())
        self.assertEqual(out_bin.read_bytes(), b"\x01\x02\x03\x04")

        disk_prov = json.loads(prov_path.read_text(encoding="utf-8"))
        self.assertEqual(disk_prov, prov)
        self.assertEqual(disk_prov["schema_version"], 1)
        self.assertEqual(disk_prov["fixture_file"], "handshake.bin")
        self.assertEqual(disk_prov["fixture_bytes"], 4)
        self.assertEqual(disk_prov["fixture_sha256"], hashlib.sha256(b"\x01\x02\x03\x04").hexdigest())
        self.assertEqual(disk_prov["source_pcap"], "login.pcap")
        self.assertEqual(disk_prov["source_pcap_sha256"], hashlib.sha256(pcap.read_bytes()).hexdigest())
        self.assertEqual(disk_prov["frame_numbers"], [1])
        self.assertEqual(disk_prov["filters"]["port"], "7777")

    def test_diff_pcaps_index_and_opcode_alignment(self) -> None:
        o1 = _eth_ipv4_udp("10.0.0.1", "10.0.0.2", 50000, 7777, b"\x01\x00\x00\x00\xde\xad\xbe\xef")
        o2 = _eth_ipv4_udp("10.0.0.1", "10.0.0.2", 50000, 7777, b"\x02\x00\xaa\xbb")
        # Server inserts an extra 0x99 heartbeat before 0x02, and flips bytes in 0x01.
        s1 = _eth_ipv4_udp("10.0.0.1", "10.0.0.2", 50000, 7777, b"\x01\x00\x00\x00\xca\xfe\xba\xbe")
        s_hb = _eth_ipv4_udp("10.0.0.1", "10.0.0.2", 50000, 7777, b"\x99\x00heartbeat")
        s2 = _eth_ipv4_udp("10.0.0.1", "10.0.0.2", 50000, 7777, b"\x02\x00\xaa\xbb")

        oracle = self.root / "oracle.pcap"
        server = self.root / "server.pcap"
        oracle.write_bytes(_build_pcap([(1.0, o1), (2.0, o2)]))
        server.write_bytes(_build_pcap([(1.0, s1), (1.5, s_hb), (2.0, s2)]))

        idx_rep = diff_pcaps(oracle, server, align="index")
        self.assertEqual(idx_rep["diff_count"], 2)  # desynced 0x02 vs 0x99
        self.assertEqual(idx_rep["diffs"][0]["first_diff_offset"], 4)
        self.assertEqual(idx_rep["diffs"][0]["diff_ranges"], [[4, 8]])

        op_rep = diff_pcaps(oracle, server, align="opcode")
        self.assertEqual(op_rep["skipped_server"], 1)
        self.assertEqual(op_rep["identical_count"], 1)
        self.assertEqual(op_rep["diff_count"], 1)
        d0 = op_rep["diffs"][0]
        self.assertEqual(d0["len_oracle"], 8)
        self.assertEqual(d0["len_server"], 8)
        self.assertEqual(d0["first_diff_offset"], 4)
        self.assertEqual(d0["oracle_hex"], "01000000deadbeef")
        self.assertEqual(d0["server_hex"], "01000000cafebabe")

        # CLI diff & inspect JSON output
        buf = io.StringIO()
        ns = argparse.Namespace(
            oracle=str(oracle), server=str(server), align="opcode", json=True,
            time=None, port=None, channel=None, filter=None, limit=10,
        )
        with redirect_stdout(buf):
            rc = execute_cmd_pcap_v2(ns)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue())["diff_count"], 1)

    def test_vault_register_list_verify_and_tamper_detection(self) -> None:
        p1 = _eth_ipv4_udp("10.0.0.1", "10.0.0.2", 50000, 7777, b"\xaa\xbb\xcc")
        src = self.root / "oracle_login.pcap"
        src.write_bytes(_build_pcap([(1.0, p1)]))

        res = register_capture(src, label="login", notes="golden capture", dirtyroom_root=self.dirtyroom)
        self.assertTrue(res["ok"])
        self.assertFalse(res["already_registered"])
        vault_file = Path(res["vault_path"])
        self.assertTrue(vault_file.is_file())
        self.assertEqual(stat.S_IMODE(vault_file.stat().st_mode) & 0o222, 0)
        self.assertEqual(res["entry"]["packet_count"], 1)

        # Idempotent re-registration with identical content
        dup_same = register_capture(src, dirtyroom_root=self.dirtyroom)
        self.assertTrue(dup_same["ok"])
        self.assertTrue(dup_same["already_registered"])

        # Refuse overwrite when content differs
        alt = self.root / "oracle_login.pcap"
        alt.write_bytes(_build_pcap([(2.0, p1), (3.0, p1)]))
        dup_diff = register_capture(alt, dirtyroom_root=self.dirtyroom)
        self.assertFalse(dup_diff["ok"])
        self.assertIn("Refusing to overwrite", dup_diff["error"])

        # List & clean verify
        listed = list_captures(dirtyroom_root=self.dirtyroom)
        self.assertEqual(listed["count"], 1)
        self.assertTrue(listed["captures"][0]["readonly"])
        ok_ver = verify_captures(dirtyroom_root=self.dirtyroom)
        self.assertTrue(ok_ver["ok"])
        self.assertEqual(ok_ver["verified"], 1)

        # Detect writable mode
        os.chmod(vault_file, 0o644)
        bad_mode = verify_captures("oracle_login.pcap", dirtyroom_root=self.dirtyroom)
        self.assertFalse(bad_mode["ok"])
        self.assertTrue(any("writable mode" in i for i in bad_mode["results"][0]["issues"]))

        # Detect tampered content
        vault_file.write_bytes(b"corrupted!")
        os.chmod(vault_file, 0o444)
        bad_hash = verify_captures("oracle_login.pcap", dirtyroom_root=self.dirtyroom)
        self.assertFalse(bad_hash["ok"])
        issues = " ".join(bad_hash["results"][0]["issues"])
        self.assertIn("sha256 mismatch", issues)
        self.assertIn("size mismatch", issues)

        # CLI list/verify smoke
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = execute_cmd_capture(argparse.Namespace(capture_action="list", json=True))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue())["count"], 1)

    def test_vault_mutation_guard_allow_and_deny(self) -> None:
        # Write tools denied
        for tool, args in [
            ("write_file", {"Path": "/proj/.dirtyroom/pcaps/vault/a.pcap", "Content": "x"}),
            ("edit_file", {"Path": ".dirtyroom/pcaps/vault/vault_manifest.json", "Target": "a", "Replacement": "b"}),
            ("create_file", {"path": "pcaps/vault/new.pcap"}),
        ]:
            verdict = check_vault_mutation_guard(tool, args)
            self.assertIsNotNone(verdict, msg=tool)
            self.assertEqual(verdict["decision"], "deny")

        # Shell mutations denied
        for cmd in [
            "echo bad > .dirtyroom/pcaps/vault/a.pcap",
            "cat x >> .dirtyroom/pcaps/vault/a.pcap",
            "rm -f .dirtyroom/pcaps/vault/a.pcap",
            "mv .dirtyroom/pcaps/vault/a.pcap /tmp/a.pcap",
            "chmod 644 .dirtyroom/pcaps/vault/a.pcap",
            "truncate -s 0 .dirtyroom/pcaps/vault/a.pcap",
            "tee .dirtyroom/pcaps/vault/a.pcap",
            "tshark -i eth0 -w .dirtyroom/pcaps/vault/cap.pcapng",
            "tcpdump -i lo -w .dirtyroom/pcaps/vault/cap.pcap",
            "dd if=/dev/zero of=.dirtyroom/pcaps/vault/a.pcap bs=1 count=4",
            "sed -i 's/a/b/' .dirtyroom/pcaps/vault/vault_manifest.json",
            "cp /tmp/fake.pcap .dirtyroom/pcaps/vault/a.pcap",
            "ls && rm .dirtyroom/pcaps/vault/a.pcap",
        ]:
            verdict = check_vault_mutation_guard("run_command", {"CommandLine": cmd}, cmd=cmd)
            self.assertIsNotNone(verdict, msg=cmd)
            self.assertEqual(verdict["decision"], "deny", msg=cmd)

        # Read-only commands allowed
        for cmd in [
            "tshark -r .dirtyroom/pcaps/vault/a.pcap -c 10",
            "tshark -r .dirtyroom/pcaps/vault/a.pcap -w /tmp/subset.pcap",
            "cp .dirtyroom/pcaps/vault/a.pcap /tmp/working_copy.pcap",
            "ls -la .dirtyroom/pcaps/vault/",
            "sha256sum .dirtyroom/pcaps/vault/a.pcap",
            "agyis re pcap .dirtyroom/pcaps/vault/a.pcap --limit 5",
            "agyis re capture verify",
            "agyis re capture list",
        ]:
            self.assertIsNone(check_vault_mutation_guard("run_command", {"CommandLine": cmd}, cmd=cmd), msg=cmd)

        # Write tool outside vault allowed
        self.assertIsNone(check_vault_mutation_guard("write_file", {"Path": "/proj/docs/notes.md"}))


if __name__ == "__main__":
    unittest.main()
