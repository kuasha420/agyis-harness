# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Differential streaming PCAP/PCAPNG decoder, filter, carver, and comparator (ADR-028, PSL-RE-001)."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import socket
import struct
import sys
from typing import Any, Dict, FrozenSet, Iterable, Iterator, List, Optional, Tuple

from harness.re.seeding import _decode_dlt_family
from harness.utils.state import atomic_write_bytes, atomic_write_json, utc_now_iso

_MAX_FRAME_BYTES = 64 * 1024 * 1024
_HASH_CHUNK_BYTES = 65536
_PCAPNG_MAGIC = b"\x0a\x0d\x0d\x0a"
_PCAP_MAGICS = {
    b"\xa1\xb2\xc3\xd4": (">", 1_000_000.0),
    b"\xd4\xc3\xb2\xa1": ("<", 1_000_000.0),
    b"\xa1\xb2\x3c\x4d": (">", 1_000_000_000.0),
    b"\x4d\x3c\xb2\xa1": ("<", 1_000_000_000.0),
}
_FILTER_SPLIT_RE = re.compile(r"\s*(?:&&|\band\b)\s*", re.I)
_FILTER_OPS = ("proto==", "port==", "src==", "dst==", "len>=", "len<=", "hex:")
_VLAN_ETHERTYPES = frozenset({0x8100, 0x88A8})
_EPOCH_THRESHOLD = 1_000_000_000.0
_PROTO_NAMES_V4 = {1: "ICMP", 6: "TCP", 17: "UDP"}
_PROTO_NAMES_V6 = {6: "TCP", 17: "UDP", 58: "ICMPv6"}


def _stream_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(_HASH_CHUNK_BYTES):
            h.update(chunk)
    return h.hexdigest()


def _parse_time_range(time_range: Optional[str]) -> Optional[Tuple[Optional[float], Optional[float]]]:
    if not time_range:
        return None
    raw = time_range.strip()
    if ".." not in raw:
        raise ValueError(f"Invalid time range '{time_range}': expected 'start..end'")
    left, right = raw.split("..", 1)
    start = float(left) if left.strip() else None
    end = float(right) if right.strip() else None
    if start is not None and end is not None and start > end:
        raise ValueError(f"Inverted time range '{time_range}': start > end")
    return start, end


def _parse_ports(ports: Any) -> Optional[FrozenSet[int]]:
    if ports is None:
        return None
    if isinstance(ports, int):
        return frozenset({ports})
    if isinstance(ports, str):
        return frozenset(int(p.strip()) for p in ports.split(",") if p.strip()) or None
    return frozenset(int(p) for p in ports) or None


def _parse_filter_clauses(filter_expr: Optional[str]) -> List[Tuple[str, str]]:
    if not filter_expr or not filter_expr.strip():
        return []
    clauses: List[Tuple[str, str]] = []
    for part in _FILTER_SPLIT_RE.split(filter_expr.strip()):
        tok = part.strip()
        if not tok:
            continue
        low = tok.lower()
        op = next((o for o in _FILTER_OPS if low.startswith(o)), None)
        if op is None:
            raise ValueError(f"Unsupported filter clause '{tok}'")
        val = tok[len(op):].strip()
        if op == "hex:":
            val = re.sub(r"\s+", "", val)
            bytes.fromhex(val)
        elif op in ("port==", "len>=", "len<="):
            int(val)
        clauses.append((op, val))
    return clauses


def _parse_pcapng_idb(body: bytes, endian: str) -> Tuple[int, float]:
    if len(body) < 8:
        return 1, 1e-6
    link_type = struct.unpack_from(endian + "H", body, 0)[0]
    ts_resol, pos = 1e-6, 8
    while pos + 4 <= len(body):
        opt_code, opt_len = struct.unpack_from(endian + "HH", body, pos)
        pos += 4
        if opt_code == 0 or pos + opt_len > len(body):
            break
        if opt_code == 9 and opt_len >= 1:
            raw = body[pos]
            ts_resol = float(2 ** -(raw & 0x7F)) if (raw & 0x80) else float(10 ** -(raw & 0x7F))
        pos += (opt_len + 3) & ~3
    return link_type, ts_resol


def _iter_pcapng_frames(f: Any) -> Iterator[Tuple[int, float, int, int, str, bytes]]:
    f.seek(0)
    endian, ifaces, frame_no = "<", [], 0
    while True:
        block_start = f.tell()
        hdr = f.read(8)
        if len(hdr) < 8:
            break
        if hdr[:4] == _PCAPNG_MAGIC:
            bom = f.read(4)
            if bom not in (b"\x4d\x3c\x2b\x1a", b"\x1a\x2b\x3c\x4d"):
                break
            endian = "<" if bom == b"\x4d\x3c\x2b\x1a" else ">"
            block_len = struct.unpack(endian + "I", hdr[4:8])[0]
            if block_len < 28:
                break
            ifaces = []
            f.seek(block_start + block_len)
            continue
        block_type, block_len = struct.unpack(endian + "II", hdr)
        if block_len < 12:
            break
        if block_type == 0x00000001 and block_len - 12 <= _MAX_FRAME_BYTES:  # IDB
            ifaces.append(_parse_pcapng_idb(f.read(block_len - 12), endian))
        elif block_type == 0x00000006 and block_len >= 32:  # EPB
            epb = f.read(20)
            if len(epb) < 20:
                break
            iface_id, ts_hi, ts_lo, cap_len, _ = struct.unpack(endian + "IIIII", epb)
            if cap_len <= _MAX_FRAME_BYTES and 32 + cap_len <= block_len:
                lt, resol = ifaces[iface_id] if iface_id < len(ifaces) else (1, 1e-6)
                pkt = f.read(cap_len)
                if len(pkt) == cap_len:
                    frame_no += 1
                    yield frame_no, ((ts_hi << 32) | ts_lo) * resol, cap_len, lt, endian, pkt
        elif block_type == 0x00000003 and block_len >= 16:  # SPB
            raw_len = f.read(4)
            if len(raw_len) < 4:
                break
            cap_len = min(struct.unpack(endian + "I", raw_len)[0], block_len - 16)
            if cap_len <= _MAX_FRAME_BYTES and len(pkt := f.read(cap_len)) == cap_len:
                frame_no += 1
                yield frame_no, 0.0, cap_len, (ifaces[0][0] if ifaces else 1), endian, pkt
        f.seek(block_start + block_len)


def _iter_raw_frames(pcap_path: Path) -> Iterator[Tuple[int, float, int, int, str, bytes]]:
    with open(pcap_path, "rb") as f:
        magic = f.read(4)
        if magic == _PCAPNG_MAGIC:
            yield from _iter_pcapng_frames(f)
            return
        spec = _PCAP_MAGICS.get(magic)
        hdr_rest = f.read(20) if spec is not None else b""
        if spec is None or len(hdr_rest) < 20:
            return
        endian, ts_div = spec
        link_type = struct.unpack(endian + "HHIIII", hdr_rest)[5]
        frame_no = 0
        while len(rec := f.read(16)) == 16:
            ts_sec, ts_sub, incl_len, _ = struct.unpack(endian + "IIII", rec)
            if incl_len > _MAX_FRAME_BYTES or len(pkt := f.read(incl_len)) < incl_len:
                break
            frame_no += 1
            yield frame_no, ts_sec + (ts_sub / ts_div), incl_len, link_type, endian, pkt


def _decode_l4(proto_num: int, l4: bytes) -> Tuple[Optional[int], Optional[int], Optional[int], bytes]:
    if proto_num not in (6, 17) or len(l4) < 4:
        return None, None, None, b""
    src_port, dst_port = struct.unpack_from(">HH", l4, 0)
    if proto_num == 6:
        flags = l4[13] if len(l4) >= 14 else None
        data_off = (l4[12] >> 4) * 4 if len(l4) >= 13 else 0
        payload = l4[data_off:] if 20 <= data_off <= len(l4) else b""
        return src_port, dst_port, flags, payload
    if len(l4) < 8:
        return src_port, dst_port, None, b""
    udp_len = struct.unpack_from(">H", l4, 4)[0]
    return src_port, dst_port, None, (l4[8:udp_len] if 8 <= udp_len <= len(l4) else l4[8:])


def _decode_l2_l3_l4(
    data: bytes, link_type: int, endian: str, frame_no: int, ts: float, incl_len: int
) -> Dict[str, Any]:
    eth_type: Optional[int] = None
    payload = data
    if link_type == 1 and len(data) >= 14:
        eth_type, off = struct.unpack_from(">H", data, 12)[0], 14
        while eth_type in _VLAN_ETHERTYPES and len(data) >= off + 4:
            eth_type, off = struct.unpack_from(">H", data, off + 2)[0], off + 4
        payload = data[off:]
    elif link_type == 113 and len(data) >= 16:
        eth_type, payload = struct.unpack_from(">H", data, 14)[0], data[16:]
    elif link_type == 276 and len(data) >= 20:
        eth_type, payload = struct.unpack_from(">H", data, 0)[0], data[20:]
    elif link_type in (0, 108) and len(data) >= 4:
        eth_type, payload = _decode_dlt_family(link_type, data[:4], endian), data[4:]
    elif link_type in (12, 101) and data:
        eth_type = 0x0800 if (data[0] >> 4) == 4 else (0x86DD if (data[0] >> 4) == 6 else None)

    proto, src_ip, dst_ip, src_port, dst_port, tcp_flags, l4_payload = "RAW", None, None, None, None, None, b""
    if eth_type == 0x0800 and len(payload) >= 20 and (payload[0] >> 4) == 4:
        ihl = (payload[0] & 0x0F) * 4
        total_len = struct.unpack_from(">H", payload, 2)[0]
        if 20 <= ihl <= len(payload):
            end = total_len if ihl <= total_len <= len(payload) else len(payload)
            pnum = payload[9]
            proto = _PROTO_NAMES_V4.get(pnum, f"IP-{pnum}")
            src_ip, dst_ip = socket.inet_ntoa(payload[12:16]), socket.inet_ntoa(payload[16:20])
            src_port, dst_port, tcp_flags, l4_payload = _decode_l4(pnum, payload[ihl:end])
    elif eth_type == 0x86DD and len(payload) >= 40 and (payload[0] >> 4) == 6:
        pnum, plen = payload[6], struct.unpack_from(">H", payload, 4)[0]
        end = 40 + plen if 40 + plen <= len(payload) else len(payload)
        proto = _PROTO_NAMES_V6.get(pnum, f"IPv6-{pnum}")
        src_ip = socket.inet_ntop(socket.AF_INET6, payload[8:24])
        dst_ip = socket.inet_ntop(socket.AF_INET6, payload[24:40])
        src_port, dst_port, tcp_flags, l4_payload = _decode_l4(pnum, payload[40:end])
    elif eth_type == 0x0806 and len(payload) >= 28:
        proto, src_ip, dst_ip = "ARP", socket.inet_ntoa(payload[14:18]), socket.inet_ntoa(payload[24:28])

    return {
        "frame_number": frame_no, "timestamp": ts, "rel_time": 0.0, "proto": proto,
        "src_ip": src_ip, "dst_ip": dst_ip, "src_port": src_port, "dst_port": dst_port,
        "tcp_flags": tcp_flags, "payload_len": incl_len,
        "l4_payload": l4_payload, "l4_payload_len": len(l4_payload),
    }


def _matches_channel(
    frame: Dict[str, Any], channel: str, client_ep: Optional[Tuple[Optional[str], Optional[int]]]
) -> bool:
    ch = channel.strip().lower()
    if ch == "c2s":
        return client_ep is not None and (frame["src_ip"], frame["src_port"]) == client_ep
    if ch == "s2c":
        return client_ep is not None and (frame["dst_ip"], frame["dst_port"]) == client_ep
    if ch.startswith(("0x", "ch:")):
        val = int(ch[3:] if ch.startswith("ch:") else ch, 0)
        pl = frame["l4_payload"]
        if not pl:
            return False
        if val <= 0xFF:
            return pl[0] == val
        return len(pl) >= 2 and val in (struct.unpack_from("<H", pl, 0)[0], struct.unpack_from(">H", pl, 0)[0])
    return frame["proto"].lower() == ch


def _matches_filter(frame: Dict[str, Any], clauses: List[Tuple[str, str]]) -> bool:
    for op, val in clauses:
        if op == "proto==" and frame["proto"].lower() != val.lower():
            return False
        if op == "port==" and int(val) not in (frame["src_port"], frame["dst_port"]):
            return False
        if op == "src==" and frame["src_ip"] != val:
            return False
        if op == "dst==" and frame["dst_ip"] != val:
            return False
        if op == "len>=" and frame["l4_payload_len"] < int(val):
            return False
        if op == "len<=" and frame["l4_payload_len"] > int(val):
            return False
        if op == "hex:" and bytes.fromhex(val) not in frame["l4_payload"]:
            return False
    return True


def iter_capture_frames(
    pcap_path: Path,
    *,
    limit: Optional[int] = None,
    time_range: Optional[str] = None,
    ports: Optional[Iterable[int] | str | int] = None,
    channel: Optional[str] = None,
    filter_expr: Optional[str] = None,
) -> Iterator[Dict[str, Any]]:
    """Stream decoded frames from classic libpcap or pcapng in O(1) memory."""
    if limit is not None and limit <= 0:
        return
    t_bounds = _parse_time_range(time_range)
    port_set = _parse_ports(ports)
    clauses = _parse_filter_clauses(filter_expr)
    first_ts: Optional[float] = None
    client_ep: Optional[Tuple[Optional[str], Optional[int]]] = None
    emitted = 0

    for frame_no, ts, incl_len, link_type, endian, pkt in _iter_raw_frames(Path(pcap_path)):
        first_ts = ts if first_ts is None else first_ts
        frame = _decode_l2_l3_l4(pkt, link_type, endian, frame_no, ts, incl_len)
        frame["rel_time"] = ts - first_ts
        if client_ep is None and frame["src_ip"] is not None and frame["src_port"] is not None:
            client_ep = (frame["src_ip"], frame["src_port"])
        if t_bounds is not None:
            start, end = t_bounds
            ref = ts if (start is not None and start > _EPOCH_THRESHOLD) else frame["rel_time"]
            if (start is not None and ref < start) or (end is not None and ref > end):
                continue
        if port_set is not None and frame["src_port"] not in port_set and frame["dst_port"] not in port_set:
            continue
        if (channel and not _matches_channel(frame, channel, client_ep)) or (clauses and not _matches_filter(frame, clauses)):
            continue
        yield frame
        emitted += 1
        if limit is not None and emitted >= limit:
            break


def carve_fixture(
    pcap_path: Path,
    out_path: Path,
    *,
    frame: Optional[int] = None,
    time_range: Optional[str] = None,
    ports: Optional[Iterable[int] | str | int] = None,
    channel: Optional[str] = None,
    filter_expr: Optional[str] = None,
    carve_mode: str = "raw",
) -> Dict[str, Any]:
    """Carve matched L4 payload bytes to out_path and write sibling .provenance.json atomically."""
    src, dst = Path(pcap_path), Path(out_path)
    chunks: List[bytes] = []
    frame_numbers: List[int] = []
    for rec in iter_capture_frames(src, time_range=time_range, ports=ports, channel=channel, filter_expr=filter_expr):
        if frame is not None and rec["frame_number"] != frame:
            continue
        chunks.append(rec["l4_payload"])
        frame_numbers.append(rec["frame_number"])
        if frame is not None:
            break
    blob = b"".join(struct.pack("<I", len(c)) + c for c in chunks) if carve_mode == "length_prefixed" else b"".join(chunks)
    atomic_write_bytes(dst, blob)
    provenance = {
        "schema_version": 1,
        "fixture_file": dst.name,
        "fixture_sha256": hashlib.sha256(blob).hexdigest(),
        "fixture_bytes": len(blob),
        "source_pcap": src.name,
        "source_pcap_sha256": _stream_sha256(src),
        "frame_numbers": frame_numbers,
        "filters": {
            "frame": frame,
            "time": time_range,
            "port": ",".join(str(p) for p in sorted(_parse_ports(ports) or ())) or None,
            "channel": channel,
            "filter": filter_expr,
        },
        "carved_at": utc_now_iso(),
    }
    atomic_write_json(dst.with_suffix(".provenance.json"), provenance, indent=2, trailing_newline=True)
    return provenance


def _compute_diff_ranges(oracle_bytes: bytes, server_bytes: bytes) -> Tuple[Optional[int], List[List[int]]]:
    min_len, max_len = min(len(oracle_bytes), len(server_bytes)), max(len(oracle_bytes), len(server_bytes))
    ranges: List[List[int]] = []
    start: Optional[int] = None
    for idx in range(min_len):
        if oracle_bytes[idx] != server_bytes[idx]:
            start = idx if start is None else start
        elif start is not None:
            ranges.append([start, idx])
            start = None
    if start is not None:
        ranges.append([start, min_len])
    if len(oracle_bytes) != len(server_bytes):
        if ranges and ranges[-1][1] == min_len:
            ranges[-1][1] = max_len
        else:
            ranges.append([min_len, max_len])
    return (ranges[0][0] if ranges else None), ranges


def _align_frames(
    oracle: List[Dict[str, Any]], server: List[Dict[str, Any]], align: str, lookahead: int = 16
) -> Tuple[List[Tuple[int, Dict[str, Any], Dict[str, Any]]], int, int]:
    if align != "opcode":
        pairs = [(i, o, s) for i, (o, s) in enumerate(zip(oracle, server))]
        return pairs, max(0, len(oracle) - len(pairs)), max(0, len(server) - len(pairs))
    key = lambda fr: (fr["proto"], fr["l4_payload"][:2])
    pairs, i, j, idx, sk_o, sk_s = [], 0, 0, 0, 0, 0
    while i < len(oracle) and j < len(server):
        ko, ks = key(oracle[i]), key(server[j])
        if ko == ks:
            pairs.append((idx, oracle[i], server[j]))
            i, j, idx = i + 1, j + 1, idx + 1
            continue
        ds = next((d for d in range(1, lookahead + 1) if j + d < len(server) and key(server[j + d]) == ko), None)
        do = next((d for d in range(1, lookahead + 1) if i + d < len(oracle) and key(oracle[i + d]) == ks), None)
        if ds is not None and (do is None or ds <= do):
            j, sk_s = j + ds, sk_s + ds
        elif do is not None:
            i, sk_o = i + do, sk_o + do
        else:
            pairs.append((idx, oracle[i], server[j]))
            i, j, idx = i + 1, j + 1, idx + 1
    return pairs, sk_o + (len(oracle) - i), sk_s + (len(server) - j)


def diff_pcaps(
    oracle_path: Path,
    server_path: Path,
    *,
    align: str = "index",
    time_range: Optional[str] = None,
    ports: Optional[Iterable[int] | str | int] = None,
    channel: Optional[str] = None,
    filter_expr: Optional[str] = None,
    max_diffs: int = 50,
    max_frames: int = 10_000,
) -> Dict[str, Any]:
    """Compare non-empty L4 payloads between oracle and server captures."""
    if align not in ("index", "opcode"):
        raise ValueError(f"Unsupported align mode '{align}': expected 'index' or 'opcode'")
    kw = {"time_range": time_range, "ports": ports, "channel": channel, "filter_expr": filter_expr}
    oracle = [f for f in iter_capture_frames(Path(oracle_path), **kw) if f["l4_payload_len"] > 0][:max_frames]
    server = [f for f in iter_capture_frames(Path(server_path), **kw) if f["l4_payload_len"] > 0][:max_frames]
    pairs, sk_o, sk_s = _align_frames(oracle, server, align)
    diffs: List[Dict[str, Any]] = []
    identical = total_diffs = 0
    for idx, fo, fs in pairs:
        bo, bs = fo["l4_payload"], fs["l4_payload"]
        first, ranges = _compute_diff_ranges(bo, bs)
        if first is None:
            identical += 1
            continue
        total_diffs += 1
        if len(diffs) < max_diffs:
            diffs.append({
                "index": idx, "oracle_frame": fo["frame_number"], "server_frame": fs["frame_number"],
                "proto": fo["proto"], "len_oracle": len(bo), "len_server": len(bs),
                "first_diff_offset": first, "diff_ranges": ranges,
                "oracle_hex": bo[:64].hex(), "server_hex": bs[:64].hex(),
            })
    return {
        "oracle": Path(oracle_path).name, "server": Path(server_path).name, "align": align,
        "oracle_frames": len(oracle), "server_frames": len(server), "compared": len(pairs),
        "identical_count": identical, "diff_count": total_diffs,
        "skipped_oracle": sk_o, "skipped_server": sk_s,
        "truncated": total_diffs > len(diffs), "diffs": diffs,
    }


def execute_cmd_pcap_v2(args: argparse.Namespace) -> int:
    """CLI handler for `agyis re pcap` v2 (inspect, carve fixture, and diff)."""
    use_json = bool(getattr(args, "json", False))
    kw = {
        "time_range": getattr(args, "time", None), "ports": getattr(args, "port", None),
        "channel": getattr(args, "channel", None), "filter_expr": getattr(args, "filter", None),
    }
    limit = getattr(args, "limit", None)
    oracle, server = getattr(args, "oracle", None), getattr(args, "server", None)
    try:
        if oracle and server:
            rep = diff_pcaps(Path(oracle), Path(server), align=getattr(args, "align", "index") or "index", max_diffs=(limit if limit is not None else 50), **kw)
            if use_json:
                print(json.dumps(rep, indent=2))
            else:
                print(f"pcap diff ({rep['align']}): {rep['compared']} paired, {rep['identical_count']} identical, {rep['diff_count']} diff(s)")
                for d in rep["diffs"]:
                    print(f"  [{d['index']}] oracle#{d['oracle_frame']} vs server#{d['server_frame']} {d['proto']} first_diff={d['first_diff_offset']} ranges={d['diff_ranges']}")
            return 0
        file_arg = getattr(args, "file", None)
        if not file_arg:
            sys.stderr.write("Error: capture file path is required.\n")
            return 1
        pcap_path, carve_out = Path(file_arg), getattr(args, "carve_fixture", None)
        if carve_out:
            prov = carve_fixture(pcap_path, Path(carve_out), frame=getattr(args, "frame", None), **kw)
            print(json.dumps(prov, indent=2) if use_json else f"carved {prov['fixture_bytes']} bytes from {len(prov['frame_numbers'])} frame(s) -> {carve_out} (sha256={prov['fixture_sha256'][:12]})")
            return 0
        frames = list(iter_capture_frames(pcap_path, limit=limit, **kw))
        if use_json:
            print(json.dumps([{**f, "l4_payload": f["l4_payload"].hex()} for f in frames], indent=2))
        else:
            for f in frames:
                ep = f"{f['src_ip']}:{f['src_port']} -> {f['dst_ip']}:{f['dst_port']}" if f["src_port"] is not None else f"{f['src_ip']} -> {f['dst_ip']}"
                print(f"  #{f['frame_number']} +{f['rel_time']:.4f}s {f['proto']} {ep} l4={f['l4_payload_len']}B")
        return 0
    except (OSError, ValueError) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 1


__all__ = ["carve_fixture", "diff_pcaps", "execute_cmd_pcap_v2", "iter_capture_frames"]
