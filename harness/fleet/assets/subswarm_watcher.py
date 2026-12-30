# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Zero-token `.system_generated/swarm/` & live conversation DB token/activity watcher over SSH `-R`."""

from __future__ import annotations

from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import stat
import sys
import threading
import time
from urllib.parse import quote, unquote, urlparse

ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
SWARM_FILES = ("swarm.json", "members.json", "plan.json", "board.jsonl")
MAX_JSON_BYTES, MAX_BOARD_BYTES, MAX_WORKERS = 256 * 1024, 512 * 1024, 64
MAX_CONV_SCAN, MAX_BLOB_BYTES, MAX_PB_FIELDS, MAX_TOKEN_VAL = 24, 1024 * 1024, 4096, 10**12
FRESH_GRACE_NS = 5_000_000_000
_STEP_LABELS = {14: "processing prompt", 15: "thinking", 23: "compacting context"}
_SAFE_IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,63}$")
_FENCED_RE = re.compile(r"(`{3,})[\s\S]*?\1")
_INLINE_RE = re.compile(r"`[^`\n]*`")
_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_.-])@([A-Za-z0-9][A-Za-z0-9_-]{0,63})(?![A-Za-z0-9_-])")
_SHOT_RE = re.compile(r"(?im)^\s*(?:[-*]\s*)?screenshot:\s*`?(/[^\s`|]+?\.(?:png|jpe?g|webp))`?(?:\s*\|\s*(.+?))?\s*$")


def _parse_activity_url(raw_url: str) -> tuple[str, int, str] | None:
    raw = str(raw_url or "").strip()
    if not raw or any(ch.isspace() or ord(ch) < 32 for ch in raw):
        return None
    try:
        parsed = urlparse(raw)
        port = parsed.port
    except ValueError:
        return None
    host, eff_port = (parsed.hostname or "").strip().lower(), (80 if port is None else int(port))
    if parsed.scheme != "http" or host not in ALLOWED_HOSTS or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment or parsed.params or not (1 <= eff_port <= 65535):
        return None
    base = (parsed.path or "").rstrip("/")
    return (host, eff_port, base) if base.endswith("/activity") else (host, eff_port, f"{('/api/board' if (not base or base == '/api') else base)}/activity")


def _is_pid_alive(pid: int) -> bool:
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0 or pid > 0xFFFFFFFF:
        return False
    if sys.platform == "win32":
        import ctypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        k32.GetExitCodeProcess.restype = ctypes.c_int
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = ctypes.c_int
        h = k32.OpenProcess(0x1000, 0, pid)
        if not h:
            return ctypes.get_last_error() == 5
        try:
            code = ctypes.c_uint32(0)
            return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False


def _parent_alive(orig_ppid: int) -> bool:
    if orig_ppid <= 1:
        return False
    if os.name != "nt" and (os.getppid() <= 1 or os.getppid() != orig_ppid):
        return False
    return _is_pid_alive(orig_ppid)


def _watched_roots() -> list[Path]:
    raw = [Path(p).expanduser() for p in (os.environ.get("AGYIS_APP_DATA_ROOTS") or "").split(os.pathsep) if p.strip()]
    raw.extend(Path(v).expanduser() for k in ("AGYIS_APP_DATA_DIR", "ANTIGRAVITY_APP_DATA_DIR") if (v := (os.environ.get(k) or "").strip()))
    home = Path(os.environ.get("HOME") or os.path.expanduser("~"))
    raw.extend((home / ".gemini" / "antigravity-cli", home / ".gemini" / "antigravity"))
    return list(dict.fromkeys(raw))


def _is_safe_cid(cid: str) -> bool:
    return bool(cid) and len(cid) <= 128 and not any(bad in cid for bad in ("/", "\\", "..", "\x00"))


def _is_real_dir(path: Path) -> bool:
    try:
        st = os.lstat(path)
        return not stat.S_ISLNK(st.st_mode) and stat.S_ISDIR(st.st_mode)
    except OSError:
        return False


class _ConvWatcher:
    """Read-only (`?mode=ro`) incremental SQLite conversation DB token & step activity reader."""

    def __init__(self, roots: list[Path], ws_norm: str, min_mt: int) -> None:
        self.roots, self.ws_norm, self.min_mt = roots, ws_norm, min_mt
        self.cid, self.last_gm_idx, self.tokens, self.model = "", -1, 0, ""
        self.sig: tuple[int, int, int, int, int, int] | None = None
        self.last_sent: tuple[object, ...] | None = None

    @staticmethod
    def norm_ws(raw: str) -> str:
        txt = unquote(raw.strip()[7:]) if str(raw or "").strip().startswith("file://") else str(raw or "").strip()
        if not txt:
            return ""
        try:
            p = Path(txt).expanduser()
            return str(p.resolve() if p.exists() else os.path.normpath(str(p))).rstrip("/")
        except OSError:
            return os.path.normpath(txt).rstrip("/")

    @staticmethod
    def _varint(mv: memoryview, pos: int, end: int) -> tuple[int, int]:
        val = shift = 0
        while pos < end and shift <= 63:
            b, pos = mv[pos], pos + 1
            if shift == 63 and b > 1:
                return -1, end
            val |= (b & 0x7F) << shift
            if not (b & 0x80):
                return val, pos
            shift += 7
        return -1, end

    @classmethod
    def _iter_pb(cls, buf: object) -> list[tuple[int, int, object]]:
        if not isinstance(buf, (bytes, bytearray, memoryview)) or len(buf) > MAX_BLOB_BYTES:
            return []
        mv, pos, end, out = memoryview(buf), 0, len(buf), []
        while pos < end and len(out) < MAX_PB_FIELDS:
            tag, pos = cls._varint(mv, pos, end)
            if tag <= 0 or (fn := tag >> 3) <= 0:
                break
            wt = tag & 7
            if wt == 0:
                if (vp := cls._varint(mv, pos, end))[0] < 0:
                    break
                out.append((fn, 0, vp[0]))
                pos = vp[1]
            elif wt == 2:
                ln, pos = cls._varint(mv, pos, end)
                if ln < 0 or pos + ln > end:
                    break
                out.append((fn, 2, mv[pos : pos + ln]))
                pos += ln
            elif (wt == 1 and pos + 8 <= end) or (wt == 5 and pos + 4 <= end):
                pos += 8 if wt == 1 else 4
            else:
                break
        return out

    @classmethod
    def decode_gen_usage(cls, blob: object) -> tuple[int, str]:
        for fn, wt, val in cls._iter_pb(blob):
            if fn == 1 and wt == 2 and isinstance(val, memoryview):
                inp, out, model = 0, 0, ""
                for sfn, swt, sval in cls._iter_pb(val):
                    if sfn == 4 and swt == 2 and isinstance(sval, memoryview):
                        for ufn, uwt, uval in cls._iter_pb(sval):
                            if uwt == 0 and isinstance(uval, int) and 0 <= uval < (1 << 63):
                                if ufn == 2:
                                    inp = min(uval, MAX_TOKEN_VAL)
                                elif ufn == 3:
                                    out = min(uval, MAX_TOKEN_VAL)
                    elif sfn == 19 and swt == 2 and isinstance(sval, memoryview) and len(sval) <= 64 and _SAFE_IDENT_RE.match(cand := bytes(sval).decode("utf-8", errors="ignore").strip()):
                        model = cand
                return min(inp + out, MAX_TOKEN_VAL), model
        return 0, ""

    @classmethod
    def decode_step_tool(cls, blob: object) -> str:
        for fn, wt, val in cls._iter_pb(blob):
            if fn == 4 and wt == 2 and isinstance(val, memoryview):
                for sfn, swt, sval in cls._iter_pb(val):
                    if sfn == 2 and swt == 2 and isinstance(sval, memoryview) and len(sval) <= 48:
                        return cand if _SAFE_IDENT_RE.match(cand := bytes(sval).decode("utf-8", errors="ignore").strip()) else ""
        return ""

    @classmethod
    def decode_workspaces(cls, blob: object) -> set[str]:
        found: set[str] = set()
        for fn, wt, val in cls._iter_pb(blob):
            if fn == 7 and wt == 2 and isinstance(val, memoryview) and len(val) <= 4096 and (norm := cls.norm_ws(bytes(val).decode("utf-8", errors="ignore"))):
                found.add(norm)
            elif fn == 1 and wt == 2 and isinstance(val, memoryview):
                found.update(norm for sfn, swt, sval in cls._iter_pb(val) if sfn in (1, 2) and swt == 2 and isinstance(sval, memoryview) and len(sval) <= 4096 and (norm := cls.norm_ws(bytes(sval).decode("utf-8", errors="ignore"))))
        return found

    @staticmethod
    def _read_reg_slice(path: Path, offset: int, size: int) -> tuple[os.stat_result | None, bytes]:
        flags, fd = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0), -1
        try:
            lst = os.lstat(path)
            if stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode):
                return None, b""
            fd = os.open(path, flags)
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode):
                return None, b""
            if offset:
                os.lseek(fd, offset, os.SEEK_SET)
            raw = os.read(fd, size)
            return fst, (raw if len(raw) == size else b"")
        except OSError:
            return None, b""
        finally:
            if fd >= 0:
                os.close(fd)

    @classmethod
    def db_sig(cls, db_path: Path) -> tuple[int, int, int, int, int, int] | None:
        try:
            st = os.lstat(db_path)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                return None
            dbfst, db_raw = cls._read_reg_slice(db_path, 24, 4)
            db_cc = int.from_bytes(db_raw, "big") if db_raw else 0
            w_mt = w_sz = w_salt = 0
            wfst, w_raw = cls._read_reg_slice(Path(f"{db_path}-wal"), 16, 8)
            if wfst is not None:
                w_mt, w_sz = wfst.st_mtime_ns, wfst.st_size
                w_salt = int.from_bytes(w_raw, "big") if w_raw else 0
            _, shm_raw = cls._read_reg_slice(Path(f"{db_path}-shm"), 0, 20)
            if shm_raw:
                shm_ich = int.from_bytes(shm_raw[8:12], sys.byteorder)
                shm_mx = int.from_bytes(shm_raw[16:20], sys.byteorder)
                w_salt = (w_salt << 64) | (shm_ich << 32) | shm_mx
            base_st = dbfst if dbfst is not None else st
            return base_st.st_mtime_ns, base_st.st_size, w_mt, w_sz, db_cc, w_salt
        except OSError:
            return None

    @classmethod
    def open_ro(cls, db_path: Path) -> sqlite3.Connection | None:
        if cls.db_sig(db_path) is None:
            return None
        try:
            conn = sqlite3.connect(f"file:{quote(str(db_path), safe='/:')}?mode=ro", uri=True, timeout=0.5)
            conn.execute("PRAGMA query_only = ON")
            conn.execute("PRAGMA busy_timeout = 500")
            return conn
        except (sqlite3.Error, OSError):
            return None

    @classmethod
    def read_workspaces(cls, db_path: Path) -> set[str]:
        if (conn := cls.open_ro(db_path)) is None:
            return set()
        try:
            row = conn.execute("SELECT data FROM trajectory_metadata_blob LIMIT 1").fetchone()
            return cls.decode_workspaces(row[0]) if (row and row[0]) else set()
        except (sqlite3.Error, OSError, TypeError, ValueError):
            return set()
        finally:
            conn.close()

    def _scan_tier2(
        self,
        candidate_roots: list[Path],
        claimed_cids: set[str] | frozenset[str],
    ) -> tuple[Path, str, tuple[int, int, int, int, int, int]] | None:
        fresh: list[tuple[int, str, Path, tuple[int, int, int, int, int, int]]] = []
        for root in candidate_roots:
            if not _is_real_dir(cdir := root / "conversations"):
                continue
            try:
                with os.scandir(cdir) as it:
                    for ent in it:
                        if ent.name.endswith(".db") and not ent.is_symlink() and _is_safe_cid(cid := ent.name[:-3]) and cid not in claimed_cids and (sig := self.db_sig(p := cdir / ent.name)) is not None and (mt := max(sig[0], sig[2])) >= self.min_mt:
                            fresh.append((mt, cid, p, sig))
            except OSError:
                continue
        fresh.sort(key=lambda item: (item[0], item[1]), reverse=True)
        matches = [(p, cid, sig) for _, cid, p, sig in fresh[:MAX_CONV_SCAN] if self.ws_norm in self.read_workspaces(p)]
        if not matches:
            return None
        if self.cid:
            for item in matches:
                if item[1] == self.cid:
                    return item
        return matches[0]

    def find_db(self, pinned_cid: str, claimed_cids: set[str] | frozenset[str] = frozenset()) -> tuple[Path, str, tuple[int, int, int, int, int, int]] | None:
        if pinned_cid:
            return next(((cand, pinned_cid, sig) for root in self.roots if _is_safe_cid(pinned_cid) and _is_real_dir(cdir := root / "conversations") and (sig := self.db_sig(cand := cdir / f"{pinned_cid}.db")) is not None), None)
        if not self.ws_norm:
            return None
        cli_roots = [r for r in self.roots if r.name.lower() not in {"antigravity", "antigravity-ide"}]
        desktop_roots = [r for r in self.roots if r.name.lower() in {"antigravity", "antigravity-ide"}]
        if (found := self._scan_tier2(cli_roots, claimed_cids)) is not None:
            return found
        return self._scan_tier2(desktop_roots, claimed_cids)

    def mark_sent(self, cid: str, sig: tuple[int, int, int, int, int, int], tokens: int, steps: int, activity: str, model: str) -> None:
        self.sig, self.last_sent = sig, (cid, tokens, steps, activity, model)

    def poll(self, db_path: Path, cid: str, sig: tuple[int, int, int, int, int, int]) -> tuple[int, int, str, str] | None:
        if self.cid == cid and self.sig == sig:
            return None
        if self.cid != cid:
            self.cid, self.last_gm_idx, self.tokens, self.model, self.sig, self.last_sent = cid, -1, 0, "", None, None
        if (conn := self.open_ro(db_path)) is None:
            return None
        steps, activity, transient_err = 0, "", False
        try:
            try:
                max_gm = int((conn.execute("SELECT COALESCE(MAX(idx), -1) FROM gen_metadata").fetchone() or (-1,))[0])
                if max_gm < self.last_gm_idx:
                    self.last_gm_idx, self.tokens = -1, 0
                if max_gm > self.last_gm_idx:
                    for idx, blob in conn.execute("SELECT idx, data FROM gen_metadata WHERE idx > ? ORDER BY idx ASC", (self.last_gm_idx,)):
                        if isinstance(blob, (bytes, bytearray, memoryview)):
                            delta, row_model = self.decode_gen_usage(blob)
                            self.tokens, self.model = min(self.tokens + delta, MAX_TOKEN_VAL), row_model or self.model
                        self.last_gm_idx = int(idx)
            except sqlite3.OperationalError as exc:
                msg = str(exc).lower()
                if "locked" in msg or "busy" in msg:
                    transient_err = True
            except (sqlite3.Error, TypeError, ValueError):
                pass
            try:
                steps = max(0, int((conn.execute("SELECT COUNT(*) FROM steps").fetchone() or (0,))[0]))
                for stype, meta in conn.execute("SELECT step_type, metadata FROM steps ORDER BY idx DESC LIMIT 5"):
                    if stype == 132 and isinstance(meta, (bytes, bytearray, memoryview)) and (tname := self.decode_step_tool(meta)):
                        activity = f"tool: {tname}"
                        break
                    if isinstance(stype, int) and stype in _STEP_LABELS:
                        activity = _STEP_LABELS[stype]
                        break
                activity = activity or ("working" if steps > 0 else "")
            except sqlite3.OperationalError as exc:
                msg = str(exc).lower()
                if "locked" in msg or "busy" in msg:
                    transient_err = True
            except (sqlite3.Error, TypeError, ValueError):
                pass
        finally:
            conn.close()
        if transient_err:
            return None
        if (self.tokens == 0 and steps == 0) or (cid, self.tokens, steps, activity, self.model) == self.last_sent:
            self.sig = sig
            return None
        return self.tokens, steps, activity, self.model


def _dir_sig(swarm_dir: Path) -> tuple[tuple[tuple[int, int], ...], int]:
    sig, max_mt = [], 0
    for name in SWARM_FILES:
        try:
            st = os.lstat(swarm_dir / name)
            ok = not stat.S_ISLNK(st.st_mode) and stat.S_ISREG(st.st_mode)
            sig.append((st.st_mtime_ns, st.st_size) if ok else (0, 0))
            if ok:
                max_mt = max(max_mt, st.st_mtime_ns)
        except OSError:
            sig.append((0, 0))
    return tuple(sig), max_mt


def _find_latest_swarm(roots: list[Path], target_cid: str, min_mt: int) -> tuple[Path, str, str, tuple[object, ...], int] | None:
    best: tuple[int, str, Path, str, tuple[object, ...]] | None = None
    for root in roots:
        low = root.name.lower()
        surface = "cli" if low.endswith("-cli") else ("ide" if low.endswith("-ide") else "desktop")
        if not _is_real_dir(brain := root / "brain"):
            continue
        if target_cid:
            cids = [target_cid]
        else:
            try:
                with os.scandir(brain) as it:
                    cids = [e.name for e in it if e.is_dir(follow_symlinks=False)]
            except OSError:
                continue
        for cid in cids:
            if not _is_safe_cid(cid):
                continue
            cdir, sdir, sd = brain / cid, brain / cid / ".system_generated", brain / cid / ".system_generated" / "swarm"
            if not (_is_real_dir(cdir) and _is_real_dir(sdir) and _is_real_dir(sd)):
                continue
            fsig, max_mt = _dir_sig(sd)
            if (fsig[0][0] == 0 and fsig[1][0] == 0 and fsig[3][0] == 0) or (not target_cid and max_mt < min_mt):
                continue
            if best is None or (max_mt, cid) > (best[0], best[1]):
                best = (max_mt, cid, sd, surface, (str(sd), fsig))
    return (best[2], best[1], best[3], best[4], best[0]) if best is not None else None


def _open_regular_bytes(path: Path, max_bytes: int, *, tail: bool = False) -> bytes | None:
    flags, fd = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0), -1
    try:
        st_l = os.lstat(path)
        if stat.S_ISLNK(st_l.st_mode) or not stat.S_ISREG(st_l.st_mode):
            return None
        fd = os.open(path, flags)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or (not tail and st.st_size > max_bytes):
            return None
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            if tail and st.st_size > max_bytes:
                fh.seek(st.st_size - max_bytes)
                raw = fh.read(max_bytes)
                return raw[raw.find(b"\n") + 1 :] if b"\n" in raw else raw
            raw = fh.read(max_bytes + 1)
            return None if (not tail and len(raw) > max_bytes) else raw[:max_bytes]
    except (OSError, ValueError):
        return None
    finally:
        if fd >= 0:
            os.close(fd)


def _read_json(path: Path) -> dict[str, object] | None:
    try:
        obj = json.loads(raw.decode("utf-8")) if (raw := _open_regular_bytes(path, MAX_JSON_BYTES, tail=False)) is not None else None
        return obj if isinstance(obj, dict) else None
    except (UnicodeDecodeError, ValueError):
        return None


def _derive_state(raw: dict[str, object]) -> tuple[str, bool]:
    ph, des = str(raw.get("phase") or "").strip().upper(), str(raw.get("desired_state") or "").strip().upper()
    if bool(raw.get("killed")) or ph == "KILLED" or des == "KILLED":
        return "killed", True
    if explicit := str(raw.get("state") or "").strip().lower():
        return explicit, explicit == "killed"
    if ph in {"STOPPED", "DONE", "COMPLETED"} or des == "STOPPED":
        return "stopped", False
    if ph in {"STARTING", "SPAWNING", "INIT"}:
        return "starting", False
    if ph in {"FAILED", "ERROR"}:
        return "failed", False
    wk = str(raw.get("wake_mode") or "").strip().lower()
    return ("waiting", False) if wk in {"mentions", "any", "waiting", "parked"} else (("working", False) if (wk == "working" or ph == "RUNNING") else ("waiting", False))


def _read_board(board_path: Path) -> tuple[int, dict[str, int], dict[str, tuple[int, list[str]]], dict[str, str], list[dict[str, object]], list[dict[str, object]], list[dict[str, object]]]:
    head, lseq, lment, ltxt, msgs, edges, shots = 0, {}, {}, {}, [], [], {}
    if (raw := _open_regular_bytes(board_path, MAX_BOARD_BYTES, tail=True)) is None:
        return head, lseq, lment, ltxt, msgs, edges, []
    for line in raw.splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        rseq = obj.get("seq")
        seq = int(rseq) if isinstance(rseq, int) and not isinstance(rseq, bool) else 0
        agent, text = str(obj.get("agent") or "").strip(), str(obj.get("text") or "")
        ts, kind = str(obj.get("time") or obj.get("created_at") or "").strip(), str(obj.get("kind") or "post").strip() or "post"
        head = max(head, seq)
        if agent:
            al = agent.lower()
            if seq >= lseq.get(al, 0):
                lseq[al], ltxt[al] = seq, next((ln.strip() for ln in text.splitlines() if ln.strip()), "")[:120]
            cleaned = _INLINE_RE.sub(" ", _FENCED_RE.sub("\n", text)) if "`" in text else text
            if tgts := list(dict.fromkeys(m.group(1).lower() for m in _MENTION_RE.finditer(cleaned) if m.group(1).lower() != al))[:8]:
                lment[al] = (seq, tgts)
                edges.extend({"seq": seq, "from": agent, "to": t, "kind": kind, "ts": ts} for t in tgts)
        for sm in _SHOT_RE.finditer(text):
            sp = sm.group(1).strip()
            shots.pop(sp, None)
            shots[sp] = {"path": sp, "caption": " ".join((sm.group(2) or "").split()[:10]), "seq": seq, "agent": agent}
        msgs.append({"seq": seq, "agent": agent, "text": text if len(text) <= 1000 else (text[:1000] + "..."), "time": ts, "kind": kind})
    return head, lseq, lment, ltxt, msgs[-40:], edges[-64:], list(shots.values())[-24:]


def _build_rollup(sd: Path, cid: str, surface: str, max_mt: int) -> dict[str, object]:
    sm, mm, plan = _read_json(sd / "swarm.json") or {}, _read_json(sd / "members.json") or {}, _read_json(sd / "plan.json")
    head, lseq, lment, ltxt, msgs, edges, shots = _read_board(sd / "board.jsonl")
    raw_m = mm.get("members") if isinstance(mm.get("members"), dict) else {}
    ptasks = plan.get("tasks") if isinstance(plan, dict) and isinstance(plan.get("tasks"), dict) else {}
    upd = datetime.fromtimestamp(max_mt / 1e9, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if max_mt > 0 else str(sm.get("created_at") or "")
    workers: list[dict[str, object]] = []
    for name, rv in raw_m.items():
        if not isinstance(rv, dict):
            continue
        state, killed = _derive_state(rv)
        nl, lr, lp = str(name).lower(), int(rv.get("last_read_seq") or 0), int(lseq.get(str(name).lower(), rv.get("last_post_seq") or 0))
        head, ew = max(head, lr), rv.get("waiting_on")
        wo = [str(x).strip() for x in ew if str(x).strip()] if isinstance(ew, list) else ([ew.strip()] if isinstance(ew, str) and ew.strip() else ([t for t in lment[nl][1] if t not in {"all", nl} and lseq.get(t, 0) < lment[nl][0]] if (not killed and state == "waiting" and nl in lment) else []))
        workers.append({"name": str(name), "role": str(rv.get("role") or "worker"), "state": state, "phase": str(rv.get("phase") or rv.get("desired_state") or state.upper()), "model": str(rv.get("applied_model") or rv.get("model") or rv.get("desired_model") or ""), "workspace_mode": str(rv.get("workspace_mode") or "inherit"), "steps": int(rv.get("steps") or 0), "last_post_seq": lp, "last_read_seq": lr, "waiting_on": wo, "killed": killed, "conversation_id": str(rv.get("conversation_id") or ""), "activity": str(rv.get("activity") or "").strip() or ltxt.get(nl, "") or str(ptasks.get(name) or "")[:120]})
        if ew and wo:
            edges.extend({"seq": lp, "from": str(name), "to": t, "kind": "waiting_on", "ts": upd} for t in wo)
    workers.sort(key=lambda w: (1 if w["killed"] else 0, 0 if w["role"] == "coordinator" else 1, str(w["name"])))
    workers = workers[:MAX_WORKERS]
    active = sum(1 for w in workers if not w["killed"] and w["state"] not in {"killed", "stopped", "done", "failed"})
    goal = plan.get("goal") if isinstance(plan, dict) and isinstance(plan.get("goal"), dict) else {}
    return {"swarm_id": str(sm.get("swarm_id") or cid).strip() or cid, "surface": surface, "title": str(mm.get("title") or goal.get("title") or "").strip(), "head": head, "active_count": active, "total_count": len(workers), "plan": plan, "workers": workers, "recent_edges": edges[-64:], "recent_messages": msgs, "screenshots": shots, "updated_at": upd}


def _http_activity(host: str, port: int, target_path: str, token: str, method: str, payload: dict[str, object] | None = None) -> tuple[int, dict[str, object] | None]:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8") if payload is not None else None
    hdrs = {"Authorization": f"Bearer {token}", "Accept": "application/json", **({"Content-Type": "application/json; charset=utf-8", "Content-Length": str(len(body))} if body is not None else {})}
    conn: http.client.HTTPConnection | None = None
    try:
        conn = http.client.HTTPConnection(host, port, timeout=3.0)
        conn.request(method, target_path, body=body, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read(16384)
        obj = json.loads(raw.decode("utf-8", errors="replace")) if raw else None
        return resp.status, (obj if isinstance(obj, dict) else None)
    except (OSError, http.client.HTTPException, ValueError):
        return 0, None
    finally:
        if conn is not None:
            conn.close()


def main() -> int:
    fid, member, tok = (os.environ.get("AGYIS_FLEET_ID") or "").strip(), (os.environ.get("AGYIS_FLEET_WORKER") or "").strip(), (os.environ.get("AGYIS_FLEET_TOKEN") or "").strip()
    if not fid or not member or not tok or (parsed := _parse_activity_url(os.environ.get("AGYIS_FLEET_BOARD_URL") or "")) is None or any(ord(c) <= 32 or ord(c) >= 127 for c in tok):
        return 1
    host, port, path = parsed
    try:
        interval = max(0.01, min(30.0, float(os.environ.get("AGYIS_FLEET_WATCH_INTERVAL") or "2.0")))
    except ValueError:
        interval = 2.0
    raw_ppid = (os.environ.get("AGYIS_FLEET_PARENT_PID") or "").strip()
    orig_ppid = int(raw_ppid) if raw_ppid.isdigit() and int(raw_ppid) > 1 else os.getppid()
    pinned_cid = (os.environ.get("AGYIS_FLEET_SWARM_CID") or os.environ.get("AGYIS_FLEET_CONV_ID") or "").strip()
    watch_subswarm, watch_tokens = (os.environ.get("AGYIS_FLEET_WATCH_SUBSWARM") or "").strip() == "1", (os.environ.get("AGYIS_FLEET_WATCH_TOKENS") or "1").strip() != "0"
    min_mt, roots, stop_ev, last_sig, claimed_cids = time.time_ns() - FRESH_GRACE_NS, _watched_roots(), threading.Event(), None, set()
    try:
        eff_ws = os.environ.get("AGYIS_FLEET_WORKSPACE") or os.getcwd()
    except OSError:
        eff_ws = os.path.expanduser("~")
    conv, lookup_q = _ConvWatcher(roots, _ConvWatcher.norm_ws(eff_ws), min_mt), f"{path}?fleet_id={quote(fid, safe='')}&member={quote(member, safe='')}"
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, lambda _s, _f: stop_ev.set())
        except (ValueError, OSError):
            pass
    while not stop_ev.is_set() and _parent_alive(orig_ppid):
        if not pinned_cid:
            st_c, obj_c = _http_activity(host, port, lookup_q, tok, "GET")
            if 200 <= st_c < 300 and isinstance(obj_c, dict):
                if isinstance(raw_cl := obj_c.get("claimed_cids"), list):
                    claimed_cids = {str(c).strip() for c in raw_cl if isinstance(c, str) and str(c).strip()}
                if _is_safe_cid(cand := str(obj_c.get("conversation_id") or "").strip()):
                    pinned_cid = cand
        if watch_tokens and (found_db := conv.find_db(pinned_cid, claimed_cids)) is not None and (tel := conv.poll(*found_db)) is not None:
            tokens, steps, activity, model = tel
            body: dict[str, object] = {"fleet_id": fid, "member": member, "tokens_used": tokens, "steps": steps, "conversation_id": found_db[1], "heuristic_cid": not bool(pinned_cid), "source": "watcher", "preserve_terminal": True, **({"activity": activity} if activity else {}), **({"model": model} if model else {})}
            if 200 <= _http_activity(host, port, path, tok, "POST", body)[0] < 300:
                conv.mark_sent(found_db[1], found_db[2], tokens, steps, activity, model)
        if (watch_subswarm or pinned_cid) and (found := _find_latest_swarm(roots, pinned_cid, min_mt)) is not None and found[3] != last_sig and 200 <= _http_activity(host, port, path, tok, "POST", {"fleet_id": fid, "member": member, "metadata_patch": {"sub_swarm": _build_rollup(found[0], found[1], found[2], found[4])}})[0] < 300:
            last_sig = found[3]
        deadline = time.monotonic() + interval
        while not stop_ev.is_set() and _parent_alive(orig_ppid) and (rem := deadline - time.monotonic()) > 0:
            stop_ev.wait(min(0.25, rem))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
