# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Zero-token remote `.system_generated/swarm/` watcher pushing rollups over SSH `-R`."""

from __future__ import annotations

from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import re
import signal
import stat
import threading
import time
from urllib.parse import urlparse

ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
SWARM_FILES = ("swarm.json", "members.json", "plan.json", "board.jsonl")
MAX_JSON_BYTES, MAX_BOARD_BYTES, MAX_WORKERS = 256 * 1024, 512 * 1024, 64
FRESH_GRACE_NS = 5_000_000_000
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
    host = (parsed.hostname or "").strip().lower()
    if parsed.scheme != "http" or host not in ALLOWED_HOSTS or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment or parsed.params:
        return None
    eff_port = 80 if port is None else int(port)
    if not (1 <= eff_port <= 65535):
        return None
    base = (parsed.path or "").rstrip("/")
    if base.endswith("/activity"):
        return host, eff_port, base
    return host, eff_port, f"{('/api/board' if (not base or base == '/api') else base)}/activity"


def _parent_alive(orig_ppid: int) -> bool:
    if orig_ppid <= 1 or os.getppid() <= 1 or os.getppid() != orig_ppid:
        return False
    try:
        os.kill(orig_ppid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _watched_roots() -> list[Path]:
    raw = [Path(p).expanduser() for p in (os.environ.get("AGYIS_APP_DATA_ROOTS") or "").split(os.pathsep) if p.strip()]
    raw.extend(Path(v).expanduser() for k in ("AGYIS_APP_DATA_DIR", "ANTIGRAVITY_APP_DATA_DIR") if (v := (os.environ.get(k) or "").strip()))
    home = Path(os.environ.get("HOME") or os.path.expanduser("~"))
    raw.extend((home / ".gemini" / "antigravity-cli", home / ".gemini" / "antigravity"))
    return list(dict.fromkeys(raw))


def _is_real_dir(path: Path) -> bool:
    try:
        st = os.lstat(path)
        return not stat.S_ISLNK(st.st_mode) and stat.S_ISDIR(st.st_mode)
    except OSError:
        return False


def _resolve_safe_swarm_dir(brain: Path, cid: str) -> Path | None:
    if not cid or any(bad in cid for bad in ("/", "\\", "..", "\x00")):
        return None
    cid_dir = brain / cid
    sys_dir = cid_dir / ".system_generated"
    sd = sys_dir / "swarm"
    return sd if (_is_real_dir(cid_dir) and _is_real_dir(sys_dir) and _is_real_dir(sd)) else None


def _dir_sig(swarm_dir: Path) -> tuple[tuple[tuple[int, int], ...], int]:
    sig, max_mt = [], 0
    for name in SWARM_FILES:
        try:
            st = os.lstat(swarm_dir / name)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                sig.append((0, 0))
                continue
            sig.append((st.st_mtime_ns, st.st_size))
            max_mt = max(max_mt, st.st_mtime_ns)
        except OSError:
            sig.append((0, 0))
    return tuple(sig), max_mt


def _find_latest_swarm(roots: list[Path], target_cid: str, min_mt: int) -> tuple[Path, str, str, tuple[object, ...], int] | None:
    best: tuple[int, str, Path, str, tuple[object, ...]] | None = None
    for root in roots:
        low = root.name.lower()
        surface = "cli" if low.endswith("-cli") else ("ide" if low.endswith("-ide") else "desktop")
        brain = root / "brain"
        if not _is_real_dir(brain):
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
            sd = _resolve_safe_swarm_dir(brain, cid)
            if sd is None:
                continue
            fsig, max_mt = _dir_sig(sd)
            if (fsig[0][0] == 0 and fsig[1][0] == 0 and fsig[3][0] == 0) or (not target_cid and max_mt < min_mt):
                continue
            if best is None or (max_mt, cid) > (best[0], best[1]):
                best = (max_mt, cid, sd, surface, (str(sd), fsig))
    return (best[2], best[1], best[3], best[4], best[0]) if best is not None else None


def _open_regular_bytes(path: Path, max_bytes: int, *, tail: bool = False) -> bytes | None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = -1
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
    raw = _open_regular_bytes(path, MAX_JSON_BYTES, tail=False)
    if raw is None:
        return None
    try:
        obj = json.loads(raw.decode("utf-8"))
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
    raw = _open_regular_bytes(board_path, MAX_BOARD_BYTES, tail=True)
    if raw is None:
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
            tgts = list(dict.fromkeys(m.group(1).lower() for m in _MENTION_RE.finditer(cleaned) if m.group(1).lower() != al))[:8]
            if tgts:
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
        head = max(head, lr)
        ew = rv.get("waiting_on")
        wo = [str(x).strip() for x in ew if str(x).strip()] if isinstance(ew, list) else ([ew.strip()] if isinstance(ew, str) and ew.strip() else ([t for t in lment[nl][1] if t not in {"all", nl} and lseq.get(t, 0) < lment[nl][0]] if (not killed and state == "waiting" and nl in lment) else []))
        workers.append({"name": str(name), "role": str(rv.get("role") or "worker"), "state": state, "phase": str(rv.get("phase") or rv.get("desired_state") or state.upper()), "model": str(rv.get("applied_model") or rv.get("model") or rv.get("desired_model") or ""), "workspace_mode": str(rv.get("workspace_mode") or "inherit"), "steps": int(rv.get("steps") or 0), "last_post_seq": lp, "last_read_seq": lr, "waiting_on": wo, "killed": killed, "conversation_id": str(rv.get("conversation_id") or ""), "activity": str(rv.get("activity") or "").strip() or ltxt.get(nl, "") or str(ptasks.get(name) or "")[:120]})
        if ew and wo:
            edges.extend({"seq": lp, "from": str(name), "to": t, "kind": "waiting_on", "ts": upd} for t in wo)
    workers.sort(key=lambda w: (1 if w["killed"] else 0, 0 if w["role"] == "coordinator" else 1, str(w["name"])))
    workers = workers[:MAX_WORKERS]
    active = sum(1 for w in workers if not w["killed"] and w["state"] not in {"killed", "stopped", "done", "failed"})
    goal = plan.get("goal") if isinstance(plan, dict) and isinstance(plan.get("goal"), dict) else {}
    return {"swarm_id": str(sm.get("swarm_id") or cid).strip() or cid, "surface": surface, "title": str(mm.get("title") or goal.get("title") or "").strip(), "head": head, "active_count": active, "total_count": len(workers), "plan": plan, "workers": workers, "recent_edges": edges[-64:], "recent_messages": msgs, "screenshots": shots, "updated_at": upd}


def _post_rollup(host: str, port: int, path: str, token: str, fleet_id: str, member: str, rollup: dict[str, object]) -> bool:
    body = json.dumps({"fleet_id": fleet_id, "member": member, "metadata_patch": {"sub_swarm": rollup}}, separators=(",", ":")).encode("utf-8")
    hdrs = {"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8", "Content-Length": str(len(body)), "Accept": "application/json"}
    conn: http.client.HTTPConnection | None = None
    try:
        conn = http.client.HTTPConnection(host, port, timeout=3.0)
        conn.request("POST", path, body=body, headers=hdrs)
        resp = conn.getresponse()
        resp.read(4096)
        return 200 <= resp.status < 300
    except (OSError, http.client.HTTPException, ValueError):
        return False
    finally:
        if conn is not None:
            conn.close()


def main() -> int:
    fid, member, tok = (os.environ.get("AGYIS_FLEET_ID") or "").strip(), (os.environ.get("AGYIS_FLEET_WORKER") or "").strip(), (os.environ.get("AGYIS_FLEET_TOKEN") or "").strip()
    parsed = _parse_activity_url(os.environ.get("AGYIS_FLEET_BOARD_URL") or "")
    if not fid or not member or not tok or parsed is None or any(ord(c) <= 32 or ord(c) >= 127 for c in tok):
        return 1
    host, port, path = parsed
    try:
        interval = max(0.01, min(30.0, float(os.environ.get("AGYIS_FLEET_WATCH_INTERVAL") or "2.0")))
    except ValueError:
        interval = 2.0
    raw_ppid = (os.environ.get("AGYIS_FLEET_PARENT_PID") or "").strip()
    orig_ppid = int(raw_ppid) if raw_ppid.isdigit() and int(raw_ppid) > 1 else os.getppid()
    target_cid, min_mt = (os.environ.get("AGYIS_FLEET_SWARM_CID") or "").strip(), time.time_ns() - FRESH_GRACE_NS
    roots, stop_ev, last_sig = _watched_roots(), threading.Event(), None
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, lambda _s, _f: stop_ev.set())
        except (ValueError, OSError):
            pass
    while not stop_ev.is_set() and _parent_alive(orig_ppid):
        found = _find_latest_swarm(roots, target_cid, min_mt)
        if found is not None and found[3] != last_sig and _post_rollup(host, port, path, tok, fid, member, _build_rollup(found[0], found[1], found[2], found[4])):
            last_sig = found[3]
        stop_ev.wait(interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
