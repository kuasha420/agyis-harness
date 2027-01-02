# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unit tests for Agyis Cleanroom RE PCAP seeding, dirtyroom hygiene, and address/xref inspection
(ADR-028, PSL-RE-001).
"""

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import sqlite3
import struct
import subprocess
import tempfile
from typing import Any, Dict, List, Optional, Tuple, Union
import unittest
from unittest.mock import MagicMock, patch

import pytest

from harness.re.scaffold import (
    get_dirtyroom_db,
    get_dirtyroom_root,
    init_dirtyroom_db,
    scaffold_dirtyroom,
)
from tests.re._fixtures import (
    isolate_registry as _isolate_registry,
    make_synthetic_pcap as _make_synthetic_pcap,
)

pytestmark = pytest.mark.unit

class TestDirtyroomSeeding(unittest.TestCase):
    """Verifies PCAP parsing, schema extensions, frame ingestion, and run linking."""

    def setUp(self):
        self.registry_path = _isolate_registry(self)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name).resolve()
        scaffold_dirtyroom(self.workspace, project_name="SeedTest")
        self.dr = self.workspace / ".dirtyroom"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_parse_pcap_packets_python(self):
        """Verifies pure-Python libpcap frame parsing across IPv4 TCP and UDP protocols."""
        from harness.re.seeding import parse_pcap_packets_python

        specs = [
            (1700000000, 500000, 6, "192.168.1.10", "192.168.1.20", 8080, 80, b"GET / HTTP/1.1\r\n"),
            (1700000001, 250000, 17, "10.0.0.1", "10.0.0.2", 5000, 5001, b"\x01\x02\x03\x04"),
        ]
        pcap_data = _make_synthetic_pcap(specs)
        pcap_file = self.dr / "pcaps" / "synthetic.pcap"
        pcap_file.write_bytes(pcap_data)

        packets = parse_pcap_packets_python(pcap_file)
        self.assertEqual(len(packets), 2)

        # Validate packet 1 (TCP)
        p1 = packets[0]
        self.assertEqual(p1["frame_number"], 1)
        self.assertEqual(p1["proto"], "TCP")
        self.assertEqual(p1["src_ip"], "192.168.1.10")
        self.assertEqual(p1["dst_ip"], "192.168.1.20")
        self.assertEqual(p1["src_port"], 8080)
        self.assertEqual(p1["dst_port"], 80)
        self.assertIn("192.168.1.10:8080 -> 192.168.1.20:80", p1["summary"])

        # Validate packet 2 (UDP)
        p2 = packets[1]
        self.assertEqual(p2["frame_number"], 2)
        self.assertEqual(p2["proto"], "UDP")
        self.assertEqual(p2["src_ip"], "10.0.0.1")
        self.assertEqual(p2["dst_ip"], "10.0.0.2")
        self.assertEqual(p2["src_port"], 5000)
        self.assertEqual(p2["dst_port"], 5001)

    def test_seed_packets_ingests_and_links_runs(self):
        """Verifies seed_packets inserts frames into packets table and establishes binary run links."""
        from harness.re.seeding import seed_packets

        specs = [
            (1700000000, 100000, 6, "192.168.1.5", "192.168.1.1", 443, 50000, b"TLS_HELLO"),
            (1700000001, 200000, 6, "192.168.1.1", "192.168.1.5", 50000, 443, b"TLS_ACK"),
        ]
        pcap_file = self.dr / "pcaps" / "session.pcap"
        pcap_file.write_bytes(_make_synthetic_pcap(specs))

        dummy_bin = self.dr / "binaries" / "ShippingPC-ChaosGame.exe"
        dummy_bin.parent.mkdir(parents=True, exist_ok=True)
        dummy_bin.write_bytes(b"\x90" * 256)

        res = seed_packets(
            pcap_path=pcap_file,
            binary_name="ShippingPC-ChaosGame.exe",
            dirtyroom_root=self.dr,
        )
        self.assertTrue(res["success"], res.get("error"))
        self.assertEqual(res["packets_ingested"], 2)
        self.assertEqual(res["binary_name"], "ShippingPC-ChaosGame.exe")
        self.assertIsNotNone(res["binary_id"])
        self.assertIsNotNone(res["run_id"])

        # Verify DB content
        db_path = self.dr / "symbols" / "dirtyroom.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()

        # Check binaries table
        cur.execute("SELECT id, name, file_size FROM binaries WHERE name = ?", ("ShippingPC-ChaosGame.exe",))
        bin_row = cur.fetchone()
        self.assertIsNotNone(bin_row)
        self.assertEqual(bin_row[1], "ShippingPC-ChaosGame.exe")
        self.assertEqual(bin_row[2], 256)

        # Check runs table
        cur.execute("SELECT id, command, binary_id, exit_code FROM runs WHERE id = ?", (res["run_id"],))
        run_row = cur.fetchone()
        self.assertIsNotNone(run_row)
        self.assertIn("seed", run_row[1])
        self.assertEqual(run_row[2], res["binary_id"])
        self.assertEqual(run_row[3], 0)

        # Check packets table
        cur.execute("SELECT count(*), min(frame_number), max(frame_number), binary_id, run_id FROM packets")
        pkt_row = cur.fetchone()
        self.assertEqual(pkt_row[0], 2)
        self.assertEqual(pkt_row[1], 1)
        self.assertEqual(pkt_row[2], 2)
        self.assertEqual(pkt_row[3], res["binary_id"])
        self.assertEqual(pkt_row[4], res["run_id"])
        conn.close()

    def test_seed_packets_auto_discovery_and_limit(self):
        """Verifies auto-discovery of PCAPs in dirtyroom and enforcement of frame limit."""
        from harness.re.seeding import seed_packets

        specs = [(1700000000 + i, 0, 17, "10.0.0.1", "10.0.0.2", 1000 + i, 2000, b"DATA") for i in range(5)]
        pcap_file = self.dr / "pcaps" / "auto_session.pcap"
        pcap_file.write_bytes(_make_synthetic_pcap(specs))

        res = seed_packets(limit=3, dirtyroom_root=self.dr)
        self.assertTrue(res["success"], res.get("error"))
        self.assertEqual(res["packets_ingested"], 3)

    def test_cmd_seed_cli_dispatch(self):
        """Verifies CLI dispatch for 'agyis re seed --json'."""
        from harness.re.seeding import cmd_seed

        specs = [(1700000000, 0, 17, "1.1.1.1", "2.2.2.2", 53, 53, b"DNS")]
        pcap_file = self.dr / "pcaps" / "cli.pcap"
        pcap_file.write_bytes(_make_synthetic_pcap(specs))

        args = argparse.Namespace(pcap=str(pcap_file), binary=None, limit=None, json=True)
        out_buf = io.StringIO()
        with patch("harness.re.seeding.get_dirtyroom_root", return_value=self.dr), \
             patch("sys.stdout", out_buf):
            ret = cmd_seed(args)
            self.assertEqual(ret, 0)
            data = json.loads(out_buf.getvalue())
            self.assertTrue(data["success"])
            self.assertEqual(data["packets_ingested"], 1)

    def test_seed_packets_corrupted_or_empty_pcap(self):
        """Verifies seed_packets handles 0-byte and truncated pcap files gracefully."""
        from harness.re.seeding import parse_pcap_packets_python, seed_packets

        empty_pcap = self.dr / "pcaps" / "empty.pcap"
        empty_pcap.write_bytes(b"")
        self.assertEqual(parse_pcap_packets_python(empty_pcap), [])

        trunc_pcap = self.dr / "pcaps" / "trunc.pcap"
        trunc_pcap.write_bytes(b"\xd4\xc3\xb2")
        self.assertEqual(parse_pcap_packets_python(trunc_pcap), [])

        res = seed_packets(pcap_path=empty_pcap, dirtyroom_root=self.dr)
        self.assertFalse(res["success"])
        self.assertIn("Failed to extract frames", res.get("error", ""))

    def test_seed_packets_missing_pcap(self):
        """Verifies seed_packets returns descriptive error when no PCAP file is found."""
        from harness.re.seeding import seed_packets

        # Remove all pcaps
        for p in (self.dr / "pcaps").glob("*"):
            if p.is_file():
                p.unlink()

        res = seed_packets(pcap_path=self.dr / "pcaps" / "nonexistent.pcap", dirtyroom_root=self.dr)
        self.assertFalse(res["success"])
        self.assertIn("No valid PCAP file found", res.get("error", ""))

    def test_parse_pcap_non_ipv4_frames(self):
        """Verifies handling of ARP and non-standard link frames."""
        from harness.re.seeding import parse_pcap_packets_python

        hdr = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
        buf = bytearray(hdr)
        # ARP frame: EtherType 0x0806
        arp_frame = b"\xff" * 6 + b"\x00" * 6 + struct.pack(">H", 0x0806) + b"\x00" * 28
        pkt_hdr = struct.pack("<IIII", 1700000000, 0, len(arp_frame), len(arp_frame))
        buf.extend(pkt_hdr)
        buf.extend(arp_frame)

        pcap_file = self.dr / "pcaps" / "arp.pcap"
        pcap_file.write_bytes(bytes(buf))

        pkts = parse_pcap_packets_python(pcap_file)
        self.assertEqual(len(pkts), 1)
        self.assertEqual(pkts[0]["proto"], "ARP")
        self.assertIn("ARP", pkts[0]["summary"])

    def test_parse_pcap_linux_sll_cooked_capture(self):
        """Verifies pure-Python decoding of Linux cooked capture (LinkType 113 / SLL)."""
        from harness.re.seeding import parse_pcap_packets_python

        # DLT_LINUX_SLL header
        hdr = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 113)
        # SLL 16-byte header: packet_type(2), arphrd(2), addr_len(2), addr(8), proto(2=0x0800 IPv4)
        sll = struct.pack(">HHHQH", 0, 1, 6, 0, 0x0800)
        # IPv4 20-byte + UDP 8-byte + 4-byte payload
        ip = b"\x45\x00\x00\x20\x00\x01\x00\x00\x40\x11\x00\x00\x0a\x00\x00\x01\x0a\x00\x00\x02"
        udp = struct.pack(">HHHH", 9999, 8888, 12, 0) + b"TEST"
        pkt_data = sll + ip + udp
        rec_hdr = struct.pack("<IIII", 1700000000, 500000, len(pkt_data), len(pkt_data))

        pcap_file = self.dr / "pcaps" / "sll.pcap"
        pcap_file.write_bytes(hdr + rec_hdr + pkt_data)

        pkts = parse_pcap_packets_python(pcap_file)
        self.assertEqual(len(pkts), 1)
        self.assertEqual(pkts[0]["proto"], "UDP")
        self.assertEqual(pkts[0]["src_ip"], "10.0.0.1")
        self.assertEqual(pkts[0]["dst_ip"], "10.0.0.2")
        self.assertEqual(pkts[0]["src_port"], 9999)
        self.assertEqual(pkts[0]["dst_port"], 8888)
        self.assertIn("10.0.0.1:9999 -> 10.0.0.2:8888", pkts[0]["summary"])

    def test_parse_pcap_ipv6_frames(self):
        """Verifies pure-Python decoding of IPv6 TCP packets."""
        from harness.re.seeding import parse_pcap_packets_python

        hdr = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
        eth = b"\x00" * 12 + struct.pack(">H", 0x86DD)  # IPv6
        # IPv6 header (40 bytes): ver(6), next_hdr(6=TCP), src (2001:db8::1), dst (2001:db8::2)
        src_bytes = socket.inet_pton(socket.AF_INET6, "2001:db8::1")
        dst_bytes = socket.inet_pton(socket.AF_INET6, "2001:db8::2")
        ip6_hdr = b"\x60\x00\x00\x00\x00\x18\x06\x40" + src_bytes + dst_bytes
        tcp_hdr = struct.pack(">HHIIHHHH", 443, 54321, 1, 0, 0x5000, 0, 0, 0)
        pkt_data = eth + ip6_hdr + tcp_hdr
        rec_hdr = struct.pack("<IIII", 1700000000, 0, len(pkt_data), len(pkt_data))

        pcap_file = self.dr / "pcaps" / "ipv6.pcap"
        pcap_file.write_bytes(hdr + rec_hdr + pkt_data)

        pkts = parse_pcap_packets_python(pcap_file)
        self.assertEqual(len(pkts), 1)
        self.assertEqual(pkts[0]["proto"], "TCP")
        self.assertEqual(pkts[0]["src_ip"], "2001:db8::1")
        self.assertEqual(pkts[0]["dst_ip"], "2001:db8::2")
        self.assertEqual(pkts[0]["src_port"], 443)
        self.assertEqual(pkts[0]["dst_port"], 54321)

    def test_seed_packets_failed_extraction_marks_run_failed(self):
        """Verifies failed packet ingestion sets run exit_code to 1 with finished_at timestamp."""
        from harness.re.seeding import seed_packets

        empty_pcap = self.dr / "pcaps" / "corrupt.pcap"
        empty_pcap.write_bytes(b"")

        res = seed_packets(pcap_path=empty_pcap, dirtyroom_root=self.dr)
        self.assertFalse(res["success"])
        run_id = res.get("run_id")
        self.assertIsNotNone(run_id)

        # Inspect runs table in SQLite
        db_path = self.dr / "symbols" / "dirtyroom.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("SELECT exit_code, finished_at FROM runs WHERE id = ?", (run_id,))
        row = cur.fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row[0], 1)
        self.assertIsNotNone(row[1])
        conn.close()

    def test_parse_pcap_packets_tshark_timeout_and_error_handling(self):
        """Verifies parse_pcap_packets_tshark passes timeout=30.0 and handles TimeoutExpired cleanly."""
        import subprocess
        from harness.re.seeding import parse_pcap_packets_tshark

        pcap_file = self.dr / "pcaps" / "dummy.pcapng"
        pcap_file.write_bytes(b"\x0a\x0d\x0d\x0a")

        with patch("shutil.which", return_value="/usr/bin/tshark"), \
             patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd=["tshark"], timeout=30.0)) as mock_run:
            pkts = parse_pcap_packets_tshark(pcap_file)
            self.assertEqual(pkts, [])
            self.assertEqual(mock_run.call_args.kwargs.get("timeout"), 30.0)

    def test_seed_packets_computes_streaming_binary_sha256(self):
        """Verifies seed_packets hashes binaries via streaming hashlib.file_digest."""
        import hashlib
        from harness.re.seeding import seed_packets

        specs = [(1700000000, 0, 6, "10.0.0.1", "10.0.0.2", 1234, 80, b"HI")]
        pcap_file = self.dr / "pcaps" / "hash_test.pcap"
        pcap_file.write_bytes(_make_synthetic_pcap(specs))

        payload = b"\xde\xad\xbe\xef" * 1024
        dummy_bin = self.dr / "binaries" / "HashTarget.exe"
        dummy_bin.parent.mkdir(parents=True, exist_ok=True)
        dummy_bin.write_bytes(payload)
        expected_sha = hashlib.sha256(payload).hexdigest()

        res = seed_packets(pcap_path=pcap_file, binary_name="HashTarget.exe", dirtyroom_root=self.dr)
        self.assertTrue(res["success"], res.get("error"))

        db_path = self.dr / "symbols" / "dirtyroom.db"
        conn = sqlite3.connect(db_path)
        try:
            row = conn.execute("SELECT sha256 FROM binaries WHERE name = ?", ("HashTarget.exe",)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row[0], expected_sha)
        finally:
            conn.close()

    def test_seed_packets_corrupted_db_invalid_limit_and_tshark_blank_lines(self):
        """Verifies clean error handling on corrupted DB, invalid limits, pcap dir skip, and tshark blank lines."""
        from harness.re.seeding import parse_pcap_packets_tshark, seed_packets

        # 1. Corrupted DB returns structured error instead of crashing
        corrupt_dr = self.workspace / "corrupt_seed_dr"
        (corrupt_dr / "symbols").mkdir(parents=True, exist_ok=True)
        (corrupt_dr / "symbols" / "dirtyroom.db").write_bytes(b"CORRUPT_HEADER_DATA")
        res_corrupt = seed_packets(dirtyroom_root=corrupt_dr)
        self.assertFalse(res_corrupt["success"])
        self.assertIn("Database error seeding packets:", res_corrupt.get("error", ""))

        # 2. Non-positive limit rejected cleanly
        self.assertFalse(seed_packets(limit=0, dirtyroom_root=self.dr)["success"])
        self.assertFalse(seed_packets(limit=-3, dirtyroom_root=self.dr)["success"])

        # 3. Auto-discovery ignores directories matching *.pcap*
        (self.dr / "pcaps" / "not_a_file.pcap.d").mkdir(parents=True, exist_ok=True)
        res_dir = seed_packets(dirtyroom_root=self.dr)
        self.assertFalse(res_dir["success"])
        self.assertIn("No valid PCAP file found", res_dir.get("error", ""))

        # 4. tshark parser skips empty/whitespace lines
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "1\t1700000000.5\tTCP\t1.2.3.4\t\t5.6.7.8\t\t1234\t\t80\t\t60\tSYN\n\n   \n"
        with patch("shutil.which", return_value="/usr/bin/tshark"), \
             patch("subprocess.run", return_value=mock_proc):
            pkts = parse_pcap_packets_tshark(self.dr / "pcaps" / "any.pcapng")
            self.assertEqual(len(pkts), 1)
            self.assertEqual(pkts[0]["proto"], "TCP")




class TestDirtyroomHygiene(unittest.TestCase):
    """Verifies lock file detection, log pruning, database vacuum, and routine hygiene."""

    def setUp(self):
        self.registry_path = _isolate_registry(self)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name).resolve()
        scaffold_dirtyroom(self.workspace, project_name="HygieneTest")
        self.dr = self.workspace / ".dirtyroom"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_clean_locks_detects_and_removes_stale_locks(self):
        """Verifies detection and unlinking of orphan Ghidra .lock files."""
        from harness.re.hygiene import clean_locks

        ghidra_dir = self.dr / "ghidra"
        sub_rep = ghidra_dir / "TestProj.rep"
        sub_rep.mkdir(parents=True, exist_ok=True)

        l1 = ghidra_dir / "TestProj.gpr.lock"
        l2 = sub_rep / "project.lock~"
        l3 = sub_rep / ".lockfile"
        for l in (l1, l2, l3):
            l.write_text("ghidra-lock-content", encoding="utf-8")

        # 1. Dry run (hermetic with no ghidra process active)
        with patch("harness.re.hygiene._is_ghidra_running", return_value=False):
            dry_res = clean_locks(self.dr, dry_run=True)
            self.assertEqual(dry_res["count"], 3)
            self.assertTrue(l1.is_file())
            self.assertTrue(l2.is_file())
            self.assertTrue(l3.is_file())

            # 2. Live execution (with no ghidra process active)
            res = clean_locks(self.dr, dry_run=False)
            self.assertEqual(res["count"], 3)
            self.assertFalse(l1.exists())
            self.assertFalse(l2.exists())
            self.assertFalse(l3.exists())

    def test_clean_locks_process_safety_guard(self):
        """Verifies active Ghidra processes prevent accidental lock deletion without force."""
        from harness.re.hygiene import clean_locks, cmd_clean

        lock_p = self.dr / "ghidra" / "active.lock"
        lock_p.write_text("active-lock", encoding="utf-8")

        with patch("harness.re.hygiene._is_ghidra_running", return_value=True):
            # Guard prevents deletion in both live and dry-run modes
            safe_res = clean_locks(self.dr, dry_run=False, force=False)
            self.assertEqual(safe_res["count"], 0)
            self.assertTrue(safe_res["ghidra_running"])
            self.assertIn("Active Ghidra process detected", safe_res.get("skipped_reason", ""))
            self.assertTrue(lock_p.is_file())

            # CLI dry-run output clearly reports active Ghidra skipped lock removal
            args = argparse.Namespace(locks=True, logs=False, vacuum=False, force=False, dry_run=True, json=False)
            out_buf = io.StringIO()
            with patch("harness.re.hygiene.get_dirtyroom_root", return_value=self.dr), \
                 patch("sys.stdout", out_buf):
                self.assertEqual(cmd_clean(args), 0)
            cli_out = out_buf.getvalue()
            self.assertIn("[SKIPPED]", cli_out)
            self.assertIn("Active Ghidra process detected", cli_out)

            # Force override deletes anyway
            force_res = clean_locks(self.dr, dry_run=False, force=True)
            self.assertEqual(force_res["count"], 1)
            self.assertFalse(lock_p.exists())

    def test_is_ghidra_running_detects_live_jvm_and_avoids_false_positives(self):
        """Verifies _is_ghidra_running detects headless Ghidra JVMs without grep/shell false positives."""
        from harness.re.hygiene import _is_ghidra_running

        fake_proc = self.workspace / "fake_proc"
        fake_proc.mkdir(parents=True, exist_ok=True)

        # Populate non-Ghidra processes including grep and bash -c wrappers mentioning Ghidra strings
        non_ghidra = {
            "1001": b"/usr/bin/python3\x00-m\x00harness.cli\x00re\x00clean\x00--locks\x00--dry-run\x00",
            "1002": b"/usr/bin/grep\x00-i\x00AnalyzeHeadless\x00/tmp/trace.log\x00",
            "1003": b"/bin/bash\x00-c\x00ps aux | grep ghidra.GhidraClassLoader\x00",
        }
        for pid, raw in non_ghidra.items():
            pdir = fake_proc / pid
            pdir.mkdir()
            (pdir / "cmdline").write_bytes(raw)

        self.assertFalse(_is_ghidra_running(proc_dir=fake_proc))

        # Add a live Ghidra headless JVM invocation (capital AnalyzeHeadless + GhidraClassLoader + ReaGhidraBridge)
        jvm_pid = fake_proc / "2488143"
        jvm_pid.mkdir()
        (jvm_pid / "cmdline").write_bytes(
            b"/usr/lib/jvm/java-27-openjdk/bin/java\x00"
            b"-Djava.system.class.loader=ghidra.GhidraClassLoader\x00"
            b"-cp\x00/opt/ghidra/Ghidra/Framework/Utility/lib/Utility.jar\x00"
            b"ghidra.Ghidra\x00"
            b"ghidra.app.util.headless.AnalyzeHeadless\x00"
            b"/mnt/fast_data/dirtyroom/ghidra\x00"
            b"PaladinsProject\x00"
            b"-postScript\x00ReaGhidraBridge.java\x00"
        )

        self.assertTrue(_is_ghidra_running(proc_dir=fake_proc))

    def test_clean_logs_pruning_preserves_active_daemon(self):
        """Verifies log pruning deletes old logs while preserving active supervisor daemon log."""
        from harness.re.hygiene import clean_logs

        logs_dir = self.dr / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)

        old_log = logs_dir / "old_headless.log"
        old_tmp = logs_dir / "scratch.tmp"
        daemon_log = logs_dir / "rea_daemon.log"
        daemon_pid = logs_dir / "rea_daemon.pid"

        old_log.write_text("old-log-text", encoding="utf-8")
        old_tmp.write_text("temp-text", encoding="utf-8")
        daemon_log.write_text("daemon-log-active", encoding="utf-8")
        daemon_pid.write_text("12345\n", encoding="utf-8")

        with patch("harness.re.hygiene._read_pid", return_value=12345), \
             patch("harness.re.hygiene._is_pid_alive", return_value=True):
            res = clean_logs(self.dr, dry_run=False)
            self.assertEqual(res["count"], 2)
            self.assertFalse(old_log.exists())
            self.assertFalse(old_tmp.exists())
            self.assertTrue(daemon_log.is_file())
            self.assertTrue(daemon_pid.is_file())

    def test_vacuum_database_optimizes_db(self):
        """Verifies vacuum_database executes VACUUM, REINDEX, and ANALYZE without corruption."""
        from harness.re.hygiene import vacuum_database

        db_path = self.dr / "symbols" / "dirtyroom.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        for i in range(100):
            cur.execute("INSERT INTO strings (binary_id, value) VALUES (1, ?)", (f"string_{i}" * 50,))
        conn.commit()
        # Delete to create free pages
        cur.execute("DELETE FROM strings WHERE id > 50")
        conn.commit()
        conn.close()

        res = vacuum_database(self.dr, dry_run=False)
        self.assertTrue(res["success"], res.get("error"))
        self.assertGreater(res["size_before"], 0)
        self.assertGreater(res["size_after"], 0)

    def test_clean_dirtyroom_orchestration_and_cmd_clean(self):
        """Verifies clean_dirtyroom and cmd_clean CLI dispatch."""
        from harness.re.hygiene import clean_dirtyroom, cmd_clean

        res = clean_dirtyroom(dry_run=True, dirtyroom_root=self.dr)
        self.assertTrue(res["success"])
        self.assertTrue(res["dry_run"])
        self.assertIn("locks", res)
        self.assertIn("logs", res)
        self.assertIn("vacuum", res)

        args = argparse.Namespace(locks=False, logs=False, vacuum=False, force=False, dry_run=True, json=True)
        out_buf = io.StringIO()
        with patch("harness.re.hygiene.get_dirtyroom_root", return_value=self.dr), \
             patch("sys.stdout", out_buf):
            ret = cmd_clean(args)
            self.assertEqual(ret, 0)
            data = json.loads(out_buf.getvalue())
            self.assertTrue(data["success"])

    def test_clean_dirtyroom_no_dirtyroom(self):
        """Verifies clean_dirtyroom returns error when no dirtyroom root is resolved."""
        from harness.re.hygiene import clean_dirtyroom

        with patch("harness.re.hygiene.get_dirtyroom_root", return_value=None):
            res = clean_dirtyroom(dirtyroom_root=None)
            self.assertFalse(res["success"])
            self.assertIn("No active dirtyroom found", res.get("error", ""))

    def test_vacuum_database_missing_db(self):
        """Verifies vacuum_database returns descriptive error if symbols DB is missing."""
        from harness.re.hygiene import vacuum_database

        empty_dir = self.workspace / "empty_dir"
        empty_dir.mkdir(parents=True, exist_ok=True)
        res = vacuum_database(empty_dir)
        self.assertFalse(res["success"])
        self.assertIn("No symbols database found", res.get("error", ""))

    def test_vacuum_database_autocommit_isolation_level(self):
        """Verifies vacuum_database succeeds in autocommit mode without transaction errors."""
        from harness.re.hygiene import vacuum_database

        db_path = self.dr / "symbols" / "dirtyroom.db"
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA journal_mode=WAL;")
        cur = conn.cursor()
        for i in range(50):
            cur.execute("INSERT INTO strings (binary_id, value) VALUES (1, ?)", (f"wal_str_{i}",))
        conn.commit()
        conn.close()

        res = vacuum_database(self.dr, dry_run=False)
        self.assertTrue(res["success"], res.get("error"))

    def test_clean_locks_and_logs_safe_stat(self):
        """Verifies clean_locks and clean_logs handle deleted/inaccessible files safely."""
        from harness.re.hygiene import _safe_stat_size, clean_locks, clean_logs

        # Safe stat returns 0 on missing/inaccessible path
        self.assertEqual(_safe_stat_size(Path("/nonexistent/file/path.lock")), 0)

        ghidra_dir = self.dr / "ghidra"
        lock_f = ghidra_dir / "temp.lock"
        lock_f.write_text("lock", encoding="utf-8")

        logs_dir = self.dr / "logs"
        log_f = logs_dir / "trace.log"
        log_f.write_text("log", encoding="utf-8")

        with patch("harness.re.hygiene._safe_stat_size", return_value=0):
            lock_res = clean_locks(self.dr, dry_run=True, force=True)
            self.assertEqual(lock_res["bytes"], 0)

            log_res = clean_logs(self.dr, dry_run=True)
            self.assertEqual(log_res["bytes"], 0)

    def test_clean_dirtyroom_explicit_vacuum_missing_db_fails(self):
        """Verifies clean_dirtyroom(vacuum=True) surfaces failure when DB is missing (DEFECT-S3-003)."""
        from harness.re.hygiene import clean_dirtyroom, cmd_clean

        empty_dir = self.workspace / "empty_dirtyroom"
        empty_dir.mkdir(parents=True, exist_ok=True)

        res = clean_dirtyroom(vacuum=True, dirtyroom_root=empty_dir)
        self.assertFalse(res["success"])
        self.assertIn("No symbols database found", res.get("error", ""))

        args = argparse.Namespace(locks=False, logs=False, vacuum=True, force=False, dry_run=False, json=True)
        out_buf = io.StringIO()
        with patch("harness.re.hygiene.get_dirtyroom_root", return_value=empty_dir), \
             patch("sys.stdout", out_buf):
            code = cmd_clean(args)
            self.assertEqual(code, 1)
            payload = json.loads(out_buf.getvalue())
            self.assertFalse(payload["success"])

    def test_clean_dirtyroom_default_all_missing_db_succeeds_but_sqlite_failure_fails(self):
        """Verifies default do_all tolerates missing DB but surfaces real SQLite failures (DEFECT-S3-003)."""
        from harness.re.hygiene import clean_dirtyroom

        # Missing DB during default do_all should not fail the whole cleanup pass
        empty_dir = self.workspace / "empty_all_dir"
        empty_dir.mkdir(parents=True, exist_ok=True)
        res_empty = clean_dirtyroom(dirtyroom_root=empty_dir)
        self.assertTrue(res_empty["success"])
        self.assertFalse(res_empty["vacuum"]["success"])

        # Real SQLite failure on corrupted DB during default do_all MUST fail
        corrupt_dir = self.workspace / "corrupt_db_dir"
        (corrupt_dir / "symbols").mkdir(parents=True, exist_ok=True)
        (corrupt_dir / "symbols" / "dirtyroom.db").write_bytes(b"NOT_A_SQLITE_DATABASE_HEADER_AT_ALL")
        res_corrupt = clean_dirtyroom(dirtyroom_root=corrupt_dir)
        self.assertFalse(res_corrupt["success"])
        self.assertIn("VACUUM execution failed", res_corrupt.get("error", ""))

    def test_clean_dirtyroom_surfaces_unlink_errors_and_multi_db_vacuum_failure(self):
        """Verifies failed lock/log unlinks are not misreported as deleted and multi-DB partial VACUUM fails cleanly."""
        from harness.re.hygiene import clean_dirtyroom, clean_locks

        # 1. PermissionError during lock unlink must not report file as deleted and must fail clean_dirtyroom
        lock_f = self.dr / "ghidra" / "locked.lock"
        lock_f.write_text("locked", encoding="utf-8")
        with patch("harness.re.hygiene._is_ghidra_running", return_value=False), \
             patch.object(Path, "unlink", side_effect=PermissionError("denied")):
            lock_res = clean_locks(self.dr, dry_run=False, force=True)
            self.assertEqual(lock_res["count"], 0)
            self.assertEqual(lock_res["bytes"], 0)
            self.assertEqual(lock_res["failed_count"], 1)

            dirty_res = clean_dirtyroom(locks=True, force=True, dirtyroom_root=self.dr)
            self.assertFalse(dirty_res["success"])
            self.assertIn("Failed to remove 1 lock file(s)", dirty_res.get("error", ""))
        self.assertTrue(lock_f.exists())
        lock_f.unlink()

        # 2. Multi-DB: first DB valid, second DB corrupted -> vacuum & clean_dirtyroom must fail
        second_db = self.dr / "symbols" / "paladins_symbols.sqlite"
        second_db.write_bytes(b"CORRUPT_SECOND_DB_BYTES")
        res_multi = clean_dirtyroom(vacuum=True, dirtyroom_root=self.dr)
        self.assertFalse(res_multi["success"])
        self.assertIn("paladins_symbols.sqlite", res_multi.get("error", ""))




def _make_synthetic_pe64(
    image_base: int = 0x140000000,
    sections: Optional[list] = None,
    extra_payload: Optional[dict] = None,
) -> bytes:
    """Generates a minimal valid PE32+ (64-bit) binary buffer for testing."""
    if sections is None:
        sections = [
            (".text", 0x1000, 0x1000, 0x1000, 0x1000, 0x60000020),
            (".rdata", 0x2000, 0x1000, 0x2000, 0x1000, 0x40000040),
            (".data", 0x3000, 0x1000, 0x3000, 0x1000, 0xC0000040),
        ]
    e_lfanew = 0x80
    dos_hdr = bytearray(e_lfanew)
    dos_hdr[0:2] = b"MZ"
    struct.pack_into("<I", dos_hdr, 0x3C, e_lfanew)

    pe_sig = b"PE\x00\x00"
    num_sec = len(sections)
    opt_hdr_size = 240
    coff_hdr = struct.pack("<HHIIIHH", 0x8664, num_sec, 0, 0, 0, opt_hdr_size, 0x0022)

    opt_hdr = bytearray(opt_hdr_size)
    struct.pack_into("<H", opt_hdr, 0, 0x20B)
    struct.pack_into("<Q", opt_hdr, 24, image_base)
    struct.pack_into("<I", opt_hdr, 32, 0x1000)
    struct.pack_into("<I", opt_hdr, 36, 0x200)

    sec_hdrs = bytearray()
    for name, vaddr, vsize, raw_off, raw_sz, chars in sections:
        name_bytes = name.encode("latin-1")[:8].ljust(8, b"\x00")
        sec_hdrs.extend(struct.pack("<8sIIIIIIHHI", name_bytes, vsize, vaddr, raw_sz, raw_off, 0, 0, 0, 0, chars))

    pe_data = bytearray(dos_hdr + pe_sig + coff_hdr + opt_hdr + sec_hdrs)
    max_raw = max(s[3] + s[4] for s in sections) if sections else len(pe_data)
    if len(pe_data) < max_raw:
        pe_data.extend(b"\x00" * (max_raw - len(pe_data)))

    if extra_payload:
        for offset, data_bytes in extra_payload.items():
            if offset + len(data_bytes) <= len(pe_data):
                pe_data[offset : offset + len(data_bytes)] = data_bytes

    return bytes(pe_data)


def _make_synthetic_pe32(
    image_base: int = 0x00400000,
    sections: Optional[list] = None,
    extra_payload: Optional[dict] = None,
) -> bytes:
    """Generates a minimal valid PE32 (32-bit) binary buffer for testing."""
    if sections is None:
        sections = [
            (".text", 0x1000, 0x1000, 0x1000, 0x1000, 0x60000020),
            (".rdata", 0x2000, 0x1000, 0x2000, 0x1000, 0x40000040),
            (".data", 0x3000, 0x1000, 0x3000, 0x1000, 0xC0000040),
        ]
    e_lfanew = 0x80
    dos_hdr = bytearray(e_lfanew)
    dos_hdr[0:2] = b"MZ"
    struct.pack_into("<I", dos_hdr, 0x3C, e_lfanew)

    pe_sig = b"PE\x00\x00"
    num_sec = len(sections)
    opt_hdr_size = 224
    coff_hdr = struct.pack("<HHIIIHH", 0x014C, num_sec, 0, 0, 0, opt_hdr_size, 0x0102)

    opt_hdr = bytearray(opt_hdr_size)
    struct.pack_into("<H", opt_hdr, 0, 0x10B)
    struct.pack_into("<I", opt_hdr, 28, image_base)
    struct.pack_into("<I", opt_hdr, 32, 0x1000)
    struct.pack_into("<I", opt_hdr, 36, 0x200)

    sec_hdrs = bytearray()
    for name, vaddr, vsize, raw_off, raw_sz, chars in sections:
        name_bytes = name.encode("latin-1")[:8].ljust(8, b"\x00")
        sec_hdrs.extend(struct.pack("<8sIIIIIIHHI", name_bytes, vsize, vaddr, raw_sz, raw_off, 0, 0, 0, 0, chars))

    pe_data = bytearray(dos_hdr + pe_sig + coff_hdr + opt_hdr + sec_hdrs)
    max_raw = max(s[3] + s[4] for s in sections) if sections else len(pe_data)
    if len(pe_data) < max_raw:
        pe_data.extend(b"\x00" * (max_raw - len(pe_data)))

    if extra_payload:
        for offset, data_bytes in extra_payload.items():
            if offset + len(data_bytes) <= len(pe_data):
                pe_data[offset : offset + len(data_bytes)] = data_bytes

    return bytes(pe_data)


class TestAddressInspectionAndToolchainHardening(unittest.TestCase):
    """Verifies Address Translation (inspect_address, agyis re addr), Smart Procedure Resolution, and Dual-Mode xrefs."""

    def setUp(self):
        self.registry_path = _isolate_registry(self)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name).resolve()
        self.cwd_patch = patch("os.getcwd", return_value=str(self.workspace))
        self.cwd_patch.start()

        # Build mock PE
        self.bin_path = self.workspace / "MockTarget.exe"
        self.bin_bytes = _make_synthetic_pe64()
        self.bin_path.write_bytes(self.bin_bytes)

        # Build mock dirtyroom SQLite database
        self.dr = self.workspace / ".dirtyroom"
        self.dr_symbols = self.dr / "symbols"
        self.dr_symbols.mkdir(parents=True, exist_ok=True)
        self.db_path = self.dr_symbols / "dirtyroom.db"

        self.conn = sqlite3.connect(self.db_path)
        cur = self.conn.cursor()
        cur.executescript("""
        CREATE TABLE binaries (id INTEGER PRIMARY KEY, name TEXT UNIQUE, sha256 TEXT, file_size INTEGER);
        INSERT INTO binaries VALUES (1, 'MockTarget.exe', 'deadbeef', 16384);

        CREATE TABLE functions (id INTEGER PRIMARY KEY, binary_id INTEGER, name TEXT, address INTEGER, size INTEGER);
        INSERT INTO functions VALUES (1, 1, 'FUN_140001000', 0x140001000, 256);
        INSERT INTO functions VALUES (2, 1, 'FUN_140001200', 0x140001200, 128);

        CREATE TABLE strings (id INTEGER PRIMARY KEY, binary_id INTEGER, address INTEGER, string_type TEXT, value TEXT, length INTEGER);
        INSERT INTO strings VALUES (1, 1, 0x140002100, 'ascii', 'HelloPaladins', 13);

        CREATE TABLE rtti_classes (id INTEGER PRIMARY KEY, binary_id INTEGER, class_name TEXT, demangled_name TEXT, type_descriptor_addr INTEGER, vtable_addr INTEGER);
        INSERT INTO rtti_classes VALUES (1, 1, '.?AVTgPlayerController@@', 'TgPlayerController', 0x140002200, 0x140002300);

        CREATE TABLE xrefs (id INTEGER PRIMARY KEY, binary_id INTEGER, from_addr INTEGER, to_addr INTEGER, xref_type TEXT);
        INSERT INTO xrefs VALUES (1, 1, 0x140001040, 0x140001200, 'CALL');
        """)
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.cwd_patch.stop()
        self.temp_dir.cleanup()

    def test_inspect_address_va_inside_function(self):
        from harness.re.address import inspect_address

        res = inspect_address(self.bin_path, "0x140001050", db_conn=self.conn)
        self.assertEqual(res["input_type"], "VA")
        self.assertEqual(res["va"], 0x140001050)
        self.assertEqual(res["va_hex"], "0x140001050")
        self.assertEqual(res["rva"], 0x1050)
        self.assertEqual(res["rva_hex"], "0x1050")
        self.assertEqual(res["file_offset"], 0x1050)
        self.assertEqual(res["section"]["name"], ".text")
        self.assertTrue(res["section"]["is_code"])
        self.assertIsNotNone(res["symbol"])
        self.assertEqual(res["symbol"]["type"], "function")
        self.assertEqual(res["symbol"]["name"], "FUN_140001000")
        self.assertEqual(res["symbol"]["offset"], 0x50)
        self.assertEqual(res["symbol"]["delta_str"], "+0x50")

    def test_inspect_address_rva_input(self):
        from harness.re.address import inspect_address

        res = inspect_address(self.bin_path, 0x1050, db_conn=self.conn)
        self.assertEqual(res["input_type"], "RVA")
        self.assertEqual(res["va"], 0x140001050)
        self.assertEqual(res["rva"], 0x1050)
        self.assertEqual(res["symbol"]["name"], "FUN_140001000")

    def test_inspect_address_data_string_and_rtti(self):
        from harness.re.address import inspect_address

        # Query string address in .rdata
        res_str = inspect_address(self.bin_path, "0x140002100", db_conn=self.conn)
        self.assertEqual(res_str["section"]["name"], ".rdata")
        self.assertFalse(res_str["section"]["is_code"])
        self.assertIsNotNone(res_str["symbol"])
        self.assertEqual(res_str["symbol"]["type"], "string")
        self.assertEqual(res_str["symbol"]["value"], "HelloPaladins")

        # Query RTTI vtable address in .rdata
        res_rtti = inspect_address(self.bin_path, "0x140002300", db_conn=self.conn)
        self.assertIsNotNone(res_rtti["symbol"])
        self.assertEqual(res_rtti["symbol"]["type"], "rtti")
        self.assertEqual(res_rtti["symbol"]["class_name"], ".?AVTgPlayerController@@")

    def test_inspect_address_nearest_function(self):
        from harness.re.address import inspect_address

        # Address 0x140001150 is between FUN_140001000 (ends 0x140001100) and FUN_140001200
        res = inspect_address(self.bin_path, "0x140001150", db_conn=self.conn)
        self.assertEqual(res["section"]["name"], ".text")
        self.assertIsNotNone(res["symbol"])
        self.assertEqual(res["symbol"]["type"], "nearest_function")
        self.assertEqual(res["symbol"]["name"], "FUN_140001000")
        self.assertEqual(res["symbol"]["offset"], 0x150)

    def test_cmd_addr_cli_pretty_and_json(self):
        from harness.commands.re import cmd_addr

        out_buf = io.StringIO()
        args = argparse.Namespace(
            address="0x140001050",
            binary=str(self.bin_path),
            json=False,
        )
        with patch("sys.stdout", out_buf), patch("harness.commands.re.get_dirtyroom_db", side_effect=lambda: sqlite3.connect(self.db_path)):
            code = cmd_addr(args)
            self.assertEqual(code, 0)
            txt = out_buf.getvalue()
            self.assertIn("=== Address Inspection: 0x140001050 (VA) ===", txt)
            self.assertIn("VA:          0x140001050", txt)
            self.assertIn("RVA:         0x1050", txt)
            self.assertIn("Section:     .text [r-x]", txt)
            self.assertIn("Procedure:   FUN_140001000 (+0x50", txt)

        # JSON mode
        json_buf = io.StringIO()
        args_json = argparse.Namespace(
            address="0x140001050",
            binary=str(self.bin_path),
            json=True,
        )
        with patch("sys.stdout", json_buf), patch("harness.commands.re.get_dirtyroom_db", side_effect=lambda: sqlite3.connect(self.db_path)):
            code = cmd_addr(args_json)
            self.assertEqual(code, 0)
            data = json.loads(json_buf.getvalue())
            self.assertEqual(data["va_hex"], "0x140001050")
            self.assertEqual(data["symbol"]["name"], "FUN_140001000")

    def test_cmd_decompile_smart_procedure_resolution(self):
        from harness.commands.re import cmd_decompile

        # Mock Ghidra project in dirtyroom
        ghidra_dir = self.dr / "ghidra"
        ghidra_dir.mkdir(parents=True, exist_ok=True)
        (ghidra_dir / "MockTarget.gpr").write_text("<project/>", encoding="utf-8")

        args = argparse.Namespace(
            procedure="0x140001050",
            binary=str(self.bin_path),
            timeout=10.0,
            no_cache=True,
        )
        out_buf = io.StringIO()
        with patch("shutil.which", return_value="/usr/local/bin/rea"), \
             patch("sys.stdout", out_buf), \
             patch("harness.commands.re.get_dirtyroom_db", return_value=self.conn), \
             patch("harness.commands.re.get_dirtyroom_root", return_value=self.dr), \
             patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="void FUN_140001000() {}", stderr="")
            code = cmd_decompile(args)
            self.assertEqual(code, 0)
            txt = out_buf.getvalue()
            self.assertIn("Auto-resolved interior address 0x140001050 to procedure FUN_140001000 (+0x50).", txt)
            # Verify subprocess was called with resolved procedure name
            call_cmd = mock_run.call_args[0][0]
            self.assertIn("--procedure", call_cmd)
            proc_idx = call_cmd.index("--procedure")
            self.assertEqual(call_cmd[proc_idx + 1], "FUN_140001000")

    def test_cmd_xrefs_dual_mode(self):
        from harness.commands.re import cmd_xrefs

        # Create binary with:
        # 1) Call instruction in .text at 0x140001080 calling 0x140001200:
        #    Opcode: 0xE8, displacement = 0x140001200 - (0x140001080 + 5) = 0x17B
        # 2) 8-byte pointer in .rdata at 0x140002050 pointing to 0x140001200
        call_off = 0x1080
        disp = 0x140001200 - (0x140000000 + call_off + 5)
        call_bytes = b"\xE8" + struct.pack("<i", disp)
        ptr_off = 0x2050
        ptr_bytes = struct.pack("<Q", 0x140001200)

        custom_pe = _make_synthetic_pe64(extra_payload={
            call_off: call_bytes,
            ptr_off: ptr_bytes,
        })
        custom_bin = self.workspace / "CustomXrefTarget.exe"
        custom_bin.write_bytes(custom_pe)

        # Register CustomXrefTarget.exe in DB
        cur = self.conn.cursor()
        cur.execute("INSERT INTO binaries VALUES (2, 'CustomXrefTarget.exe', 'hash2', 16384)")
        cur.execute("INSERT INTO xrefs VALUES (2, 2, 0x140001040, 0x140001200, 'CALL')")
        self.conn.commit()

        # 1. Type: all (should find sqlite xref, code scan xref, and data ptr xref)
        out_buf = io.StringIO()
        args_all = argparse.Namespace(
            target="0x140001200",
            binary=str(custom_bin),
            type="all",
            json=True,
        )
        with patch("sys.stdout", out_buf), patch("harness.commands.re.get_dirtyroom_db", return_value=self.conn):
            code = cmd_xrefs(args_all)
            self.assertEqual(code, 0)
            items = json.loads(out_buf.getvalue())
            sources = {item["source"] for item in items}
            self.assertIn("sqlite", sources)
            self.assertIn("code_scan", sources)
            self.assertIn("data_scan", sources)

        # 2. Type: code (should find sqlite:CALL and code_scan, but NOT data_scan)
        out_code = io.StringIO()
        args_code = argparse.Namespace(
            target="0x140001200",
            binary=str(custom_bin),
            type="code",
            json=True,
        )
        with patch("sys.stdout", out_code), patch("harness.commands.re.get_dirtyroom_db", return_value=self.conn):
            code = cmd_xrefs(args_code)
            self.assertEqual(code, 0)
            items = json.loads(out_code.getvalue())
            sources = {item["source"] for item in items}
            self.assertIn("code_scan", sources)
            self.assertNotIn("data_scan", sources)

        # 3. Type: data (should find data_scan, but NOT code_scan)
        out_data = io.StringIO()
        args_data = argparse.Namespace(
            target="0x140001200",
            binary=str(custom_bin),
            type="data",
            json=True,
        )
        with patch("sys.stdout", out_data), patch("harness.commands.re.get_dirtyroom_db", return_value=self.conn):
            code = cmd_xrefs(args_data)
            self.assertEqual(code, 0)
            items = json.loads(out_data.getvalue())
            sources = {item["source"] for item in items}
            self.assertIn("data_scan", sources)
            self.assertNotIn("code_scan", sources)

    def test_cmd_addr_and_execute_cmd_addr_connection_closure(self):
        """Verifies Defect 1: SQLite connection is reliably closed in finally block."""
        from harness.commands.re import cmd_addr
        from harness.re.address import execute_cmd_addr

        # 1. execute_cmd_addr with provided connection (error path closes connection)
        mock_conn = MagicMock()
        mock_conn.cursor.side_effect = sqlite3.OperationalError("Mock DB Error")
        args = argparse.Namespace(address="0x140001050", binary=str(self.bin_path), json=True)
        with contextlib.redirect_stderr(io.StringIO()):
            code = execute_cmd_addr(args, conn=mock_conn)
        self.assertEqual(code, 1)
        mock_conn.close.assert_called_once()

        # 2. cmd_addr wraps execute_cmd_addr and closes connection
        mock_conn2 = MagicMock()
        mock_conn2.cursor.side_effect = sqlite3.OperationalError("Mock DB Error")
        with patch("harness.commands.re.get_dirtyroom_db", return_value=mock_conn2), \
             contextlib.redirect_stderr(io.StringIO()):
            code = cmd_addr(args)
        self.assertEqual(code, 1)
        mock_conn2.close.assert_called()

    def test_xrefs_code_scan_zero_offset_first_byte(self):
        """Verifies Defect 2: Code scan detects CALL at offset 0 (first byte of section)."""
        from harness.re.xrefs import find_cross_references

        # Put CALL (0xE8) at the very start of .text section (raw_offset 0x1000)
        target_va = 0x140001500
        call_off = 0x1000  # i = 0 within section
        disp = target_va - (0x140000000 + call_off + 5)
        call_bytes = b"\xE8" + struct.pack("<i", disp)

        pe_bytes = _make_synthetic_pe64(extra_payload={call_off: call_bytes})
        p = self.workspace / "ZeroOffsetCall.exe"
        p.write_bytes(pe_bytes)

        xrefs = find_cross_references(p, target_va, xref_type_filter="code")
        self.assertEqual(len(xrefs), 1)
        self.assertEqual(xrefs[0]["from_address"], 0x140001000)
        self.assertEqual(xrefs[0]["source"], "code_scan")
        self.assertEqual(xrefs[0]["xref_type"], "code:CALL")

    def test_xrefs_function_attribution_size_boundary(self):
        """Verifies Defect 3: Symbol is not falsely attributed if target is outside function bounds."""
        from harness.re.xrefs import find_cross_references

        # FUN_140001000 is at 0x140001000 with size 256 (ends at 0x140001100)
        # Put CALL instruction at 0x140001150 (outside function bounds) calling 0x140001200
        target_va = 0x140001200
        call_off = 0x1150
        disp = target_va - (0x140000000 + call_off + 5)
        call_bytes = b"\xE8" + struct.pack("<i", disp)

        pe_bytes = _make_synthetic_pe64(extra_payload={call_off: call_bytes})
        p = self.workspace / "OutOfBounds.exe"
        p.write_bytes(pe_bytes)

        # Register OutBounds.exe in DB with distinct binary_id so Mode A xrefs don't overlap
        cur = self.conn.cursor()
        cur.execute("INSERT INTO binaries VALUES (99, 'OutOfBounds.exe', 'h99', 16384)")
        self.conn.commit()

        xrefs = find_cross_references(p, target_va, xref_type_filter="code", conn=self.conn)
        self.assertEqual(len(xrefs), 1)
        self.assertEqual(xrefs[0]["from_address"], 0x140001150)
        # Must NOT be attributed to FUN_140001000 because 0x140001150 > 0x140001000 + 256
        self.assertEqual(xrefs[0]["symbol"], "unknown")

    def test_rtti_schema_reflection_legacy_and_extended(self):
        """Verifies Defect 4: Schema reflection supports both Schema A (name, vtable_address) and Schema B."""
        from harness.re.address import inspect_address
        from harness.re.xrefs import find_cross_references

        db_path = self.workspace / "schema_a.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.executescript("""
        CREATE TABLE binaries (id INTEGER PRIMARY KEY, name TEXT UNIQUE, sha256 TEXT, file_size INTEGER);
        INSERT INTO binaries VALUES (1, 'SchemaATarget.exe', 'hash', 16384);

        CREATE TABLE functions (id INTEGER PRIMARY KEY, binary_id INTEGER, name TEXT, address INTEGER, size INTEGER);

        CREATE TABLE strings (id INTEGER PRIMARY KEY, binary_id INTEGER, value TEXT, address INTEGER, length INTEGER);

        CREATE TABLE rtti_classes (id INTEGER PRIMARY KEY, binary_id INTEGER, name TEXT, vtable_address INTEGER, base_classes TEXT);
        INSERT INTO rtti_classes VALUES (1, 1, 'MyLegacyClass', 0x140002000, '');
        """)
        conn.commit()

        # 1. inspect_address with Schema A (at vtable_address 0x140002000)
        res = inspect_address(self.bin_path, "0x140002000", db_conn=conn)
        self.assertIsNotNone(res["symbol"])
        self.assertEqual(res["symbol"]["type"], "rtti")
        self.assertEqual(res["symbol"]["class_name"], "MyLegacyClass")

        # 2. find_cross_references with Schema A (xref at 0x140002050 inside vtable starting at 0x140002000)
        ptr_off = 0x2050
        target_fn = 0x140001000
        ptr_bytes = struct.pack("<Q", target_fn)
        pe_bytes = _make_synthetic_pe64(extra_payload={ptr_off: ptr_bytes})
        p = self.workspace / "SchemaATarget.exe"
        p.write_bytes(pe_bytes)

        xrefs = find_cross_references(p, target_fn, xref_type_filter="data", conn=conn)
        self.assertEqual(len(xrefs), 1)
        # Symbol should attribute to vtable MyLegacyClass + 0x50
        self.assertIn("MyLegacyClass", xrefs[0]["symbol"])
        conn.close()

    def test_xrefs_pe32_4byte_pointer(self):
        """Verifies Defect 6: 32-bit PE uses 4-byte (<I) pointer scan in data sections."""
        from harness.re.address import inspect_address, parse_pe_sections
        from harness.re.xrefs import find_cross_references

        target_va = 0x00401200
        ptr_off = 0x2050
        ptr_bytes = struct.pack("<I", target_va)

        pe32_bytes = _make_synthetic_pe32(image_base=0x00400000, extra_payload={ptr_off: ptr_bytes})
        p = self.workspace / "App32.exe"
        p.write_bytes(pe32_bytes)

        # 1. Verify parse_pe_sections reports is_64bit=False
        pe_info = parse_pe_sections(p)
        self.assertFalse(pe_info.is_64bit)
        self.assertEqual(pe_info[0], 0x00400000)

        # 2. Verify inspect_address handles 32-bit PE
        addr_res = inspect_address(p, "0x00402050")
        self.assertFalse(addr_res["is_64bit"])
        self.assertEqual(addr_res["image_base"], 0x00400000)
        self.assertEqual(addr_res["rva"], 0x2050)

        # 3. Verify find_cross_references finds the 4-byte pointer
        xrefs = find_cross_references(p, target_va, xref_type_filter="data")
        self.assertEqual(len(xrefs), 1)
        self.assertEqual(xrefs[0]["from_address"], 0x00400000 + ptr_off)
        self.assertEqual(xrefs[0]["source"], "data_scan")
        self.assertIn("data_ptr", xrefs[0]["xref_type"])

    def test_binary_id_scoping_address_and_xrefs(self):
        """Verifies Defect 7: binary_id scopes function and symbol lookup when binary is known."""
        from harness.re.address import inspect_address
        from harness.re.xrefs import find_cross_references

        db_path = self.workspace / "multi_bin.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.executescript("""
        CREATE TABLE binaries (id INTEGER PRIMARY KEY, name TEXT UNIQUE, sha256 TEXT, file_size INTEGER);
        INSERT INTO binaries VALUES (10, 'BinOne.exe', 'hash1', 16384);
        INSERT INTO binaries VALUES (20, 'BinTwo.exe', 'hash2', 16384);

        CREATE TABLE functions (id INTEGER PRIMARY KEY, binary_id INTEGER, name TEXT, address INTEGER, size INTEGER);
        INSERT INTO functions VALUES (1, 10, 'FuncInBinOne', 0x140001000, 256);
        INSERT INTO functions VALUES (2, 20, 'FuncInBinTwo', 0x140001000, 256);

        CREATE TABLE strings (id INTEGER PRIMARY KEY, binary_id INTEGER, value TEXT, address INTEGER, length INTEGER, encoding TEXT);
        CREATE TABLE rtti_classes (id INTEGER PRIMARY KEY, binary_id INTEGER, name TEXT, vtable_address INTEGER, base_classes TEXT);
        """)
        conn.commit()

        bin1 = self.workspace / "BinOne.exe"
        bin1.write_bytes(_make_synthetic_pe64())
        bin2 = self.workspace / "BinTwo.exe"
        bin2.write_bytes(_make_synthetic_pe64())

        # BinOne inspect_address -> FuncInBinOne
        res1 = inspect_address(bin1, "0x140001020", db_conn=conn)
        self.assertEqual(res1["symbol"]["name"], "FuncInBinOne")

        # BinTwo inspect_address -> FuncInBinTwo
        res2 = inspect_address(bin2, "0x140001020", db_conn=conn)
        self.assertEqual(res2["symbol"]["name"], "FuncInBinTwo")
        conn.close()

    def test_cmd_decompile_single_connection(self):
        """Verifies Defect 9: get_dirtyroom_db is called only once in cmd_decompile."""
        from harness.commands.re import cmd_decompile

        ghidra_dir = self.dr / "ghidra"
        ghidra_dir.mkdir(parents=True, exist_ok=True)
        (ghidra_dir / "MockTarget.gpr").write_text("<project/>", encoding="utf-8")

        args = argparse.Namespace(
            procedure="0x140001050",
            binary=str(self.bin_path),
            timeout=10.0,
            no_cache=True,
        )
        call_count = 0
        def counting_get_db(*a, **kw):
            nonlocal call_count
            call_count += 1
            return sqlite3.connect(self.db_path)

        out_buf = io.StringIO()
        with patch("shutil.which", return_value="/usr/local/bin/rea"), \
             patch("sys.stdout", out_buf), \
             patch("harness.commands.re.get_dirtyroom_db", side_effect=counting_get_db), \
             patch("harness.commands.re.get_dirtyroom_root", return_value=self.dr), \
             patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="void FUN_140001000() {}", stderr="")
            code = cmd_decompile(args)
            self.assertEqual(code, 0)
            self.assertEqual(call_count, 1)

    def test_no_tmp_test_path_sniffing(self):
        """Verifies Defect 5: No 'tmp' in str(dr) or 'test' in path sniffing in safety hook or tool checks."""
        import inspect
        from harness.hooks import command_safety_hook
        from harness.runtime import tool_checks_rea

        src_hook = inspect.getsource(command_safety_hook)
        src_rea = inspect.getsource(tool_checks_rea)

        self.assertNotIn('"tmp" in str(dr)', src_hook)
        self.assertNotIn('"test" in str(dr)', src_hook)
        self.assertNotIn('"tmp" in cp_str', src_rea)
        self.assertNotIn('"test" in cp_str', src_rea)


    def test_elf64_address_inspection_and_xrefs(self):
        """Verifies pure-stdlib ELF64 parsing, VA/RVA/FileOffset translation, and xrefs (DRIFT-P1-13)."""
        import struct
        from harness.re.address import inspect_address, parse_binary_sections
        from harness.re.xrefs import find_cross_references

        elf_path = self.workspace / "sample_elf64"
        # Build minimal valid ELF64 little-endian binary:
        # 64B Ehdr + 56B Phdr (PT_LOAD at vaddr 0x400000) + code at 0x1000 + .shstrtab + 3 Shdrs
        shstrtab = b"\x00.text\x00.shstrtab\x00"
        code_off = 0x200
        code_va = 0x400200
        target_va = 0x400210
        # CALL target_va from code_va (disp = 0x10 - 5 = 11)
        code_bytes = b"\xe8" + struct.pack("<i", target_va - (code_va + 5)) + b"\xc3" + b"\x90" * 16
        shstr_off = 0x300
        shoff = 0x400

        ehdr = struct.pack(
            "<16sHHIQQQIHHHHHH",
            b"\x7fELF\x02\x01\x01" + b"\x00" * 9,
            2, 62, 1, code_va, 64, shoff, 0, 64, 56, 1, 64, 3, 2,
        )
        phdr = struct.pack("<IIQQQQQQ", 1, 5, 0, 0x400000, 0x400000, 0x500, 0x500, 0x1000)
        sh_null = struct.pack("<IIQQQQIIQQ", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        sh_text = struct.pack("<IIQQQQIIQQ", 1, 1, 6, code_va, code_off, len(code_bytes), 0, 0, 16, 0)
        sh_str = struct.pack("<IIQQQQIIQQ", 7, 3, 0, 0, shstr_off, len(shstrtab), 0, 0, 1, 0)

        buf = bytearray(0x500)
        buf[0:64] = ehdr
        buf[64:120] = phdr
        buf[code_off : code_off + len(code_bytes)] = code_bytes
        buf[shstr_off : shstr_off + len(shstrtab)] = shstrtab
        buf[shoff : shoff + 64] = sh_null
        buf[shoff + 64 : shoff + 128] = sh_text
        buf[shoff + 128 : shoff + 192] = sh_str
        elf_path.write_bytes(bytes(buf))

        info = parse_binary_sections(elf_path)
        self.assertEqual(info.binary_format, "ELF")
        self.assertTrue(info.is_64bit)
        self.assertEqual(info.image_base, 0x400000)

        res = inspect_address(elf_path, hex(code_va))
        self.assertEqual(res["va"], code_va)
        self.assertEqual(res["file_offset"], code_off)
        self.assertEqual(res["section"]["name"], ".text")

        xrefs = find_cross_references(elf_path, target_va, xref_type_filter="code")
        self.assertEqual(len(xrefs), 1)
        self.assertEqual(xrefs[0]["from_address"], code_va)

    def test_inspect_address_file_offset_strictly_inside_section_boundary(self):
        """Translates FileOffset strictly inside section (addr_int > raw_offset) to exact RVA."""
        from harness.re.address import _classify_address, inspect_address

        sections = [(".text", 0x1000, 0x1000, 0x400, 0x400, 0x60000020)]
        pe_path = self.workspace / "OffsetDelta.exe"
        pe_path.write_bytes(_make_synthetic_pe64(sections=sections))

        res = inspect_address(pe_path, "0x420")
        self.assertEqual(res["input_type"], "FileOffset")
        self.assertEqual(res["rva"], 0x1020)
        self.assertEqual(res["va"], 0x140001020)
        self.assertEqual(res["file_offset"], 0x420)
        self.assertEqual(res["section"]["name"], ".text")

        input_type, va, rva, sec, file_offset = _classify_address(
            0x420,
            0x140000000,
            [{"name": ".text", "rva": 0x1000, "virtual_size": 0x1000, "raw_offset": 0x400, "raw_size": 0x400}],
        )
        self.assertEqual(input_type, "FileOffset")
        self.assertEqual(rva, 0x1020)
        self.assertEqual(va, 0x140001020)
        self.assertEqual(file_offset, 0x420)
        self.assertIsNotNone(sec)

        from harness.re import address as addr_mod

        orig_parse = addr_mod.parse_binary_sections
        try:
            addr_mod.parse_binary_sections = lambda _p: (0x140000000, [])
            tuple_res = inspect_address(pe_path, "0x140001020")
            self.assertIs(tuple_res["is_64bit"], True)
            self.assertEqual(tuple_res["architecture"], "unknown")
            self.assertEqual(tuple_res["rva"], 0x1020)
        finally:
            addr_mod.parse_binary_sections = orig_parse

    def test_parse_int_address_rejects_none_and_booleans(self):
        """parse_int_address strictly rejects None, True, and False (never treating bool as int)."""
        from harness.re.address_symbols import parse_int_address

        self.assertIsNone(parse_int_address(None))
        self.assertIsNone(parse_int_address(True))
        self.assertIsNone(parse_int_address(False))
        self.assertEqual(parse_int_address(True, default=-1), -1)
        self.assertEqual(parse_int_address(False, default=7), 7)
        self.assertEqual(parse_int_address("0x140001020"), 0x140001020)
        self.assertEqual(parse_int_address("deadbeef"), 0xDEADBEEF)
        self.assertEqual(parse_int_address("00401000"), 0x00401000)
        self.assertEqual(parse_int_address("0001234"), 1234)

    def test_xrefs_resolve_binary_id_none_conn_and_rtti_sqlite_error_preserves_func_name(self):
        """_resolve_xref_binary_id(None) returns None and rtti_classes SQLite error keeps resolved func_name."""
        from harness.re.xrefs import _resolve_xref_binary_id, find_cross_references

        self.assertIsNone(_resolve_xref_binary_id(None, "MockTarget.exe"))
        self.assertEqual(_resolve_xref_binary_id(self.conn, "MockTarget.exe"), 1)
        self.assertIsNone(_resolve_xref_binary_id(self.conn, "MissingTarget.exe"))

        db_path = self.workspace / "broken_rtti.db"
        conn = sqlite3.connect(db_path)
        try:
            cur = conn.cursor()
            cur.executescript("""
            CREATE TABLE binaries (id INTEGER PRIMARY KEY, name TEXT UNIQUE, sha256 TEXT, file_size INTEGER);
            INSERT INTO binaries VALUES (1, 'BrokenRtti.exe', 'h1', 16384);
            CREATE TABLE functions (id INTEGER PRIMARY KEY, binary_id INTEGER, name TEXT, address INTEGER, size INTEGER);
            INSERT INTO functions VALUES (1, 1, 'FuncInDataSection', 0x140002050, 16);
            CREATE TABLE rtti_classes (id INTEGER PRIMARY KEY, name TEXT);
            """)
            conn.commit()

            pe_bytes = _make_synthetic_pe64(extra_payload={0x2050: struct.pack("<Q", 0x140001000)})
            pe_path = self.workspace / "BrokenRtti.exe"
            pe_path.write_bytes(pe_bytes)

            xrefs = find_cross_references(pe_path, 0x140001000, xref_type_filter="data", conn=conn)
            self.assertEqual(len(xrefs), 1)
            self.assertEqual(xrefs[0]["symbol"], "FuncInDataSection + 0x0")
        finally:
            conn.close()

    def test_xrefs_helper_contracts_query_scan_and_symbol_lookup(self):
        """Directly exercises _query_sqlite_xrefs, _scan_code_xrefs, _scan_data_xrefs, and _lookup_xref_symbol."""
        from harness.re.xrefs import (
            _lookup_xref_symbol,
            _query_sqlite_xrefs,
            _scan_code_xrefs,
            _scan_data_xrefs,
        )

        # 1. _query_sqlite_xrefs with conn=None returns None and leaves found_map empty
        empty_map: Dict[int, Dict[str, Any]] = {}
        self.assertIsNone(_query_sqlite_xrefs(None, None, 0x140001200, "all", empty_map))
        self.assertEqual(empty_map, {})

        # 2. _query_sqlite_xrefs with binary_id=None against table having binary_id col, and binary_id=1 without col
        with_bid_conn = sqlite3.connect(":memory:")
        no_bid_conn = sqlite3.connect(":memory:")
        try:
            with_bid_conn.execute(
                "CREATE TABLE xrefs (id INTEGER PRIMARY KEY, binary_id INTEGER, from_addr INTEGER, to_addr INTEGER, xref_type TEXT)"
            )
            with_bid_conn.execute("INSERT INTO xrefs VALUES (1, 1, 0x140001010, 0x140001200, 'CALL')")
            with_bid_conn.commit()
            fm_none_bid: Dict[int, Dict[str, Any]] = {}
            _query_sqlite_xrefs(with_bid_conn, None, 0x140001200, "all", fm_none_bid)
            self.assertIn(0x140001010, fm_none_bid)

            no_bid_conn.execute(
                "CREATE TABLE xrefs (id INTEGER PRIMARY KEY, from_addr INTEGER, to_addr INTEGER, xref_type TEXT)"
            )
            no_bid_conn.execute("INSERT INTO xrefs VALUES (1, 0x140001020, 0x140001200, 'CALL')")
            no_bid_conn.commit()
            fm_with_bid: Dict[int, Dict[str, Any]] = {}
            _query_sqlite_xrefs(no_bid_conn, 1, 0x140001200, "all", fm_with_bid)
            self.assertIn(0x140001020, fm_with_bid)
        finally:
            with_bid_conn.close()
            no_bid_conn.close()

        # 3. _scan_code_xrefs matches either sec['name'] in ('.text', 'code') OR sec.get('is_code') + EOF boundary
        target_va = 0x140001500
        disp_a = target_va - (0x140001000 + 5)
        disp_b = target_va - (0x140002000 + 5)
        buf = bytearray(0x200)
        buf[0x00:0x05] = b"\xE8" + struct.pack("<i", disp_a)
        buf[0x100:0x105] = b"\xE9" + struct.pack("<i", disp_b)
        code_map: Dict[int, Dict[str, Any]] = {}
        _scan_code_xrefs(
            io.BytesIO(bytes(buf)),
            len(buf),
            0x140000000,
            [
                {"name": ".text", "rva": 0x1000, "raw_offset": 0x0, "raw_size": 0x100, "is_code": False},
                {"name": "INIT", "rva": 0x2000, "raw_offset": 0x100, "raw_size": 0x100, "is_code": True},
            ],
            target_va,
            code_map,
        )
        self.assertIn(0x140001000, code_map)
        self.assertIn(0x140002000, code_map)

        # 4. _scan_data_xrefs returns None on struct.error (negative target_va) and matches name/is_data variants + EOF boundary
        err_map: Dict[int, Dict[str, Any]] = {}
        self.assertIsNone(_scan_data_xrefs(io.BytesIO(b"\x00" * 32), 32, 0x140000000, [], -1, True, err_map))
        self.assertEqual(err_map, {})

        ptr_bytes = struct.pack("<Q", target_va)
        dbuf = bytearray(0x30)
        dbuf[0x00:0x08] = ptr_bytes
        dbuf[0x10:0x18] = ptr_bytes
        dbuf[0x20:0x28] = ptr_bytes
        data_map: Dict[int, Dict[str, Any]] = {}
        _scan_data_xrefs(
            io.BytesIO(bytes(dbuf)),
            len(dbuf),
            0x140000000,
            [
                {"name": ".rdata", "rva": 0x1000, "raw_offset": 0x0, "raw_size": 0x10, "is_data": False},
                {"name": ".rodata", "rva": 0x2000, "raw_offset": 0x10, "raw_size": 0x10, "is_data": False},
                {"name": ".const", "rva": 0x3000, "raw_offset": 0x20, "raw_size": 0x10, "is_data": True},
            ],
            target_va,
            True,
            data_map,
        )
        self.assertIn(0x140001000, data_map)
        self.assertIn(0x140002000, data_map)
        self.assertIn(0x140003000, data_map)

        # 5. _lookup_xref_symbol scopes by binary_id and short-circuits on non-data known code functions
        sym_conn = sqlite3.connect(":memory:")
        try:
            sym_conn.executescript("""
            CREATE TABLE functions (id INTEGER PRIMARY KEY, binary_id INTEGER, name TEXT, address INTEGER, size INTEGER);
            INSERT INTO functions VALUES (1, 10, 'FuncBin10', 0x140001000, 256);
            INSERT INTO functions VALUES (2, 20, 'FuncBin20', 0x140001000, 256);
            CREATE TABLE rtti_classes (id INTEGER PRIMARY KEY, binary_id INTEGER, name TEXT, vtable_address INTEGER);
            INSERT INTO rtti_classes VALUES (1, 10, 'OverlapClass', 0x140001000);
            """)
            cur = sym_conn.cursor()
            self.assertEqual(
                _lookup_xref_symbol(cur, 0x140001050, {"xref_type": "code:CALL", "section": ".text"}, 10),
                "FuncBin10 + 0x50",
            )
            self.assertEqual(
                _lookup_xref_symbol(cur, 0x140001050, {"xref_type": "code:CALL", "section": ".text"}, 20),
                "FuncBin20 + 0x50",
            )
            self.assertIn(
                " + 0x50",
                _lookup_xref_symbol(cur, 0x140001050, {"xref_type": "code:CALL", "section": ".text"}, None),
            )
            self.assertEqual(
                _lookup_xref_symbol(cur, 0x140001050, {"xref_type": "sqlite:data", "section": ""}, 10),
                "vtable OverlapClass + 0x50",
            )
        finally:
            sym_conn.close()

        # Homebrew Caskroom discovery picks newest Ghidra version (reverse=True)
        from harness.re.preanalyze import find_ghidra_headless

        with tempfile.TemporaryDirectory() as td:
            cask_root = Path(td)
            old_bin = cask_root / "11.1" / "ghidra_11.1" / "support" / "analyzeHeadless"
            new_bin = cask_root / "11.3" / "ghidra_11.3" / "support" / "analyzeHeadless"
            nonexec_bin = cask_root / "11.4" / "ghidra_11.4" / "support" / "analyzeHeadless"
            for b in (old_bin, new_bin, nonexec_bin):
                b.parent.mkdir(parents=True)
                b.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                b.chmod(0o644 if b == nonexec_bin else 0o755)
            def _map_path(arg):
                if str(arg) == "/opt/homebrew/Caskroom/ghidra":
                    return cask_root
                return cask_root / "__absent__"

            real_access = os.access

            def _fake_access(path, mode):
                if os.name == "nt" and (mode & os.X_OK) and Path(path) == nonexec_bin:
                    return False
                return real_access(path, mode)

            with (
                patch("harness.re.preanalyze.shutil.which", return_value=None),
                patch("harness.re.preanalyze.os.environ.get", return_value=""),
                patch("harness.re.preanalyze.os.access", side_effect=_fake_access),
                patch("harness.re.preanalyze.Path", side_effect=_map_path) as mock_path,
            ):
                mock_path.home.return_value = cask_root / "__home__"
                found_gh = find_ghidra_headless()
            self.assertEqual(found_gh, new_bin.resolve())

if __name__ == "__main__":
    unittest.main()
