# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Self-upgrade, checksum verification, dev-checkout guard, and cloned-plugin updater (`agyis upgrade`).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Optional, Tuple
import urllib.error
import urllib.request

from harness import __version__
from harness.delivery.constants import DEFAULT_PLUGIN_DIR, DeliveryMode
from harness.delivery.copy_install import build_frozen_wheel
from harness.delivery.installer import PluginInstaller
from harness.runtime.hygiene_checks import check_cloned_plugins
from harness.utils.context import get_config_dir

GITHUB_REPO = "kuasha420/agyis-harness"
GITHUB_RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases"
DEFAULT_HTTP_TIMEOUT = 15.0
MAX_RELEASE_JSON_BYTES = 2 * 1024 * 1024
MAX_CHECKSUMS_BYTES = 128 * 1024
MAX_WHEEL_BYTES = 100 * 1024 * 1024
VALID_CHANNELS = ("auto", "stable", "rc", "dev")

_SEMVER_RE = re.compile(r"^[vV]?(\d+)\.(\d+)\.(\d+)(?:[.-]?([0-9A-Za-z.-]+))?$")
_SHA256_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})\s+[* ]?(.+)$")


def parse_semver_version(
    raw: str,
) -> Optional[Tuple[Tuple[int, int, int], Tuple[int, int, Tuple[int, ...]], bool, str]]:
    """Parse SemVer string into ((major, minor, patch), pre_key, is_prerelease, channel_kind)."""
    cleaned = str(raw or "").strip().split("+", 1)[0]
    m = _SEMVER_RE.match(cleaned)
    if not m:
        return None
    base = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    suffix = m.group(4)
    if not suffix:
        return base, (1, 0, ()), False, "stable"

    low = suffix.lower()
    if "dev" in low:
        rank, chan = 0, "dev"
    elif low.startswith("alpha") or re.match(r"^a\d", low):
        rank, chan = 1, "rc"
    elif low.startswith("beta") or re.match(r"^b\d", low):
        rank, chan = 2, "rc"
    elif "rc" in low or re.match(r"^c\d", low):
        rank, chan = 3, "rc"
    else:
        rank, chan = 4, "rc"
    nums = tuple(int(n) for n in re.findall(r"\d+", suffix))
    return base, (0, rank, nums), True, chan


def resolve_effective_channel(channel: str, installed_version: str) -> str:
    """Resolve 'auto' release channel based on installed version (GA vs pre-release/dev)."""
    if channel not in VALID_CHANNELS:
        raise ValueError(f"Unsupported channel '{channel}'. Choose from: {', '.join(VALID_CHANNELS)}")
    if channel != "auto":
        return channel
    parsed = parse_semver_version(installed_version)
    if parsed and parsed[2]:
        return parsed[3]
    return "stable"


def select_target_release(
    releases: List[Dict[str, Any]],
    installed_version: str,
    *,
    channel: str = "auto",
    target_version: Optional[str] = None,
) -> Tuple[Optional[Dict[str, Any]], str]:
    """Select the target GitHub release matching requested version or channel."""
    eff_channel = resolve_effective_channel(channel, installed_version)
    non_draft = [r for r in releases if isinstance(r, dict) and not r.get("draft")]

    if target_version:
        want = target_version.strip().lstrip("vV")
        for rel in non_draft:
            tag = str(rel.get("tag_name") or "").strip().lstrip("vV")
            if tag == want:
                return rel, eff_channel
        return None, eff_channel

    candidates: List[Tuple[Tuple[Any, ...], Dict[str, Any]]] = []
    for rel in non_draft:
        tag = str(rel.get("tag_name") or "").strip()
        parsed = parse_semver_version(tag)
        if parsed is None:
            continue
        base, pre_key, parsed_pre, parsed_chan = parsed
        is_pre = bool(rel.get("prerelease")) or parsed_pre
        if eff_channel == "stable" and is_pre:
            continue
        if eff_channel == "rc" and is_pre and parsed_chan == "dev":
            continue
        candidates.append(((base, pre_key), rel))

    if not candidates:
        return None, eff_channel
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1], eff_channel


def _github_get_bytes(url: str, *, accept: str, max_bytes: int, timeout: float) -> bytes:
    """Perform bounded HTTPS GET request with clean headers and timeout."""
    req = urllib.request.Request(
        url,
        headers={
            "Accept": accept,
            "User-Agent": f"agyis-harness/{__version__}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise RuntimeError(f"Download from {url} exceeded {max_bytes} byte safety limit.")
    return data


def fetch_github_releases(
    repo: str = GITHUB_REPO,
    *,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> List[Dict[str, Any]]:
    """Fetch recent GitHub releases metadata for repo."""
    url = f"https://api.github.com/repos/{repo}/releases?per_page=30"
    raw = _github_get_bytes(
        url,
        accept="application/vnd.github+json",
        max_bytes=MAX_RELEASE_JSON_BYTES,
        timeout=timeout,
    )
    parsed = json.loads(raw.decode("utf-8"))
    if not isinstance(parsed, list):
        raise RuntimeError("Unexpected GitHub releases payload (expected list).")
    return parsed


def fetch_github_release_by_tag(
    version: str,
    repo: str = GITHUB_REPO,
    *,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> Optional[Dict[str, Any]]:
    """Fetch a specific GitHub release by tag (trying v-prefixed and bare tag forms)."""
    clean = version.strip().lstrip("vV")
    for tag in (f"v{clean}", clean):
        url = f"https://api.github.com/repos/{repo}/releases/tags/{tag}"
        try:
            raw = _github_get_bytes(
                url,
                accept="application/vnd.github+json",
                max_bytes=MAX_RELEASE_JSON_BYTES,
                timeout=timeout,
            )
            data = json.loads(raw.decode("utf-8"))
            if isinstance(data, dict) and not data.get("draft"):
                return data
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                continue
            raise
    return None


def parse_sha256sums(text: str) -> Dict[str, str]:
    """Parse sha256sum manifest lines into {basename: lowercase_hex_digest}."""
    digests: Dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        m = _SHA256_LINE_RE.match(stripped)
        if not m:
            continue
        digest, fname = m.group(1).lower(), Path(m.group(2).strip()).name
        digests[fname] = digest
    return digests


def verify_wheel_sha256(wheel_path: Path, sums_text: str) -> str:
    """Fail-closed SHA256 digest verification for a downloaded wheel against SHA256SUMS.txt."""
    digests = parse_sha256sums(sums_text)
    expected = digests.get(wheel_path.name)
    if not expected:
        raise RuntimeError(
            f"Missing SHA256 entry for '{wheel_path.name}' in SHA256SUMS.txt; refusing unverified upgrade."
        )
    h = hashlib.sha256()
    with open(wheel_path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    actual = h.hexdigest().lower()
    if not hmac.compare_digest(actual, expected):
        raise RuntimeError(
            f"SHA256 mismatch for '{wheel_path.name}': expected {expected}, got {actual}."
        )
    return actual


def _find_release_assets(release: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Locate required .whl and SHA256SUMS.txt assets in a GitHub release."""
    assets = release.get("assets") or []
    wheel_asset: Optional[Dict[str, Any]] = None
    sums_asset: Optional[Dict[str, Any]] = None
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        if name == "SHA256SUMS.txt":
            sums_asset = asset
        elif name.endswith(".whl"):
            if wheel_asset is None or name.startswith("agyis_harness-"):
                wheel_asset = asset

    tag = str(release.get("tag_name") or "unknown")
    if not wheel_asset or not wheel_asset.get("browser_download_url"):
        raise RuntimeError(f"Release {tag} is missing a downloadable .whl asset.")
    if not sums_asset or not sums_asset.get("browser_download_url"):
        raise RuntimeError(f"Release {tag} is missing SHA256SUMS.txt; refusing unverified upgrade.")
    return wheel_asset, sums_asset


def download_and_verify_wheel(
    release: Dict[str, Any],
    dest_dir: Path,
    *,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> Tuple[Path, str]:
    """Download SHA256SUMS.txt and .whl into dest_dir and verify checksum before returning."""
    wheel_asset, sums_asset = _find_release_assets(release)
    sums_bytes = _github_get_bytes(
        str(sums_asset["browser_download_url"]),
        accept="application/octet-stream",
        max_bytes=MAX_CHECKSUMS_BYTES,
        timeout=timeout,
    )
    sums_text = sums_bytes.decode("utf-8", errors="replace")
    wheel_name = Path(str(wheel_asset["name"])).name
    wheel_bytes = _github_get_bytes(
        str(wheel_asset["browser_download_url"]),
        accept="application/octet-stream",
        max_bytes=MAX_WHEEL_BYTES,
        timeout=timeout,
    )
    wheel_path = dest_dir / wheel_name
    wheel_path.write_bytes(wheel_bytes)
    digest = verify_wheel_sha256(wheel_path, sums_text)
    return wheel_path, digest


def detect_dev_symlink_checkout(plugin_dir: Optional[Path] = None) -> Optional[Path]:
    """Return resolved git checkout path if active agyis-harness plugin is a dev symlink."""
    candidates: List[Path] = []
    if plugin_dir is not None:
        candidates.append(Path(plugin_dir))
    else:
        env_plugins = (os.environ.get("AGYIS_PLUGINS_DIR") or "").strip()
        if env_plugins:
            candidates.append(Path(env_plugins))
        else:
            candidates.append(get_config_dir() / "plugins" / "agyis-harness")
            candidates.append(DEFAULT_PLUGIN_DIR)

    for cand in candidates:
        if cand.is_symlink():
            try:
                resolved = cand.resolve()
            except OSError:
                continue
            if (resolved / ".git").exists() and (resolved / "pyproject.toml").is_file():
                return resolved
    return None


def _resolve_uv_binary() -> str:
    """Resolve uv executable path or raise RuntimeError."""
    uv_bin = shutil.which("uv")
    if not uv_bin:
        cand = Path.home() / ".local" / "bin" / "uv"
        if cand.is_file() and os.access(cand, os.X_OK):
            uv_bin = str(cand)
    if not uv_bin:
        raise RuntimeError("'uv' executable not found on PATH or ~/.local/bin/uv.")
    return uv_bin


def _resolve_agyis_binary() -> str:
    """Resolve installed agyis executable path."""
    agyis_bin = shutil.which("agyis")
    if not agyis_bin:
        cand = Path.home() / ".local" / "bin" / "agyis"
        if cand.is_file() and os.access(cand, os.X_OK):
            agyis_bin = str(cand)
    return agyis_bin or "agyis"


def _run_post_upgrade_doctor(agyis_bin: Optional[str] = None) -> Dict[str, Any]:
    """Run post-upgrade doctor summary via newly installed CLI or in-process fallback."""
    resolved_bin = agyis_bin or _resolve_agyis_binary()
    if resolved_bin and Path(resolved_bin).is_file():
        proc = subprocess.run(
            [resolved_bin, "doctor", "--json"],
            capture_output=True,
            text=True,
            timeout=30.0,
            check=False,
        )
        if proc.stdout.strip():
            try:
                data = json.loads(proc.stdout)
                if isinstance(data, dict) and "summary" in data:
                    return {
                        "exit_code": proc.returncode,
                        "summary": data["summary"],
                        "telemetry_daemon": (data.get("telemetry_daemon") or {}).get("state"),
                    }
            except json.JSONDecodeError:
                pass
    from harness.runtime.doctor import DEFAULT_MATRIX, run_doctor

    audit = run_doctor(DEFAULT_MATRIX)
    summ = audit.get("summary", {})
    rc = 1 if summ.get("missing", 0) > 0 or summ.get("outdated", 0) > 0 else 0
    return {
        "exit_code": rc,
        "summary": summ,
        "telemetry_daemon": (audit.get("telemetry_daemon") or {}).get("state"),
    }


def _install_wheel_and_sync(
    wheel_path: Path,
    *,
    no_restart: bool = False,
) -> Tuple[str, Dict[str, Any]]:
    """Install verified wheel via uv tool install --force, sync surfaces, and run doctor."""
    uv_bin = _resolve_uv_binary()
    inst_proc = subprocess.run(
        [uv_bin, "tool", "install", "--force", str(wheel_path)],
        capture_output=True,
        text=True,
        timeout=120.0,
        check=False,
    )
    if inst_proc.returncode != 0:
        detail = (inst_proc.stderr or inst_proc.stdout or "").strip()
        raise RuntimeError(f"uv tool install failed (exit {inst_proc.returncode}): {detail}")

    agyis_bin = _resolve_agyis_binary()
    sync_cmd = [agyis_bin, "install", "--copy", "--all-surfaces"]
    if no_restart:
        sync_cmd.append("--no-restart")
    sync_proc = subprocess.run(
        sync_cmd,
        capture_output=True,
        text=True,
        timeout=60.0,
        check=False,
    )
    if sync_proc.returncode != 0:
        detail = (sync_proc.stderr or sync_proc.stdout or "").strip()
        raise RuntimeError(f"Surface sync failed (exit {sync_proc.returncode}): {detail}")

    return agyis_bin, _run_post_upgrade_doctor(agyis_bin)


def upgrade_dev_checkout(
    checkout_dir: Path,
    *,
    check: bool = False,
    dry_run: bool = False,
    no_restart: bool = False,
) -> Dict[str, Any]:
    """Guard dirty dev symlink checkouts and perform clean ff-only pull + rebuild + sync."""
    st_proc = subprocess.run(
        ["git", "-C", str(checkout_dir), "status", "--porcelain"],
        capture_output=True,
        text=True,
        timeout=10.0,
        check=False,
    )
    is_dirty = bool(st_proc.stdout.strip()) if st_proc.returncode == 0 else False

    if check:
        behind = 0
        upstream: Optional[str] = None
        up_proc = subprocess.run(
            ["git", "-C", str(checkout_dir), "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
            capture_output=True, text=True, timeout=5.0, check=False,
        )
        if up_proc.returncode == 0 and up_proc.stdout.strip():
            upstream = up_proc.stdout.strip()
            subprocess.run(
                ["git", "-C", str(checkout_dir), "fetch", "--quiet"],
                capture_output=True, text=True, timeout=15.0, check=False,
            )
            cnt_proc = subprocess.run(
                ["git", "-C", str(checkout_dir), "rev-list", "--left-right", "--count", f"HEAD...{upstream}"],
                capture_output=True, text=True, timeout=5.0, check=False,
            )
            parts = cnt_proc.stdout.strip().split()
            if cnt_proc.returncode == 0 and len(parts) == 2 and parts[1].isdigit():
                behind = int(parts[1])
        return {
            "success": True,
            "mode": "dev_symlink",
            "status": "update_available" if behind > 0 else "up_to_date",
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "dirty": is_dirty,
            "upstream": upstream,
            "behind": behind,
            "update_available": behind > 0,
        }

    if is_dirty:
        return {
            "success": False,
            "mode": "dev_symlink",
            "status": "blocked_dirty",
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "dirty": True,
            "message": (
                f"Refusing to mutate dirty dev symlink checkout at {checkout_dir}. "
                "Commit or stash local changes first."
            ),
        }

    if dry_run:
        return {
            "success": True,
            "mode": "dev_symlink",
            "status": "dry_run",
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "dirty": False,
            "planned_actions": [
                f"git -C {checkout_dir} pull --ff-only",
                "rebuild local wheel & install via uv tool install --force",
                "sync Antigravity surfaces",
            ],
        }

    pull_proc = subprocess.run(
        ["git", "-C", str(checkout_dir), "pull", "--ff-only"],
        capture_output=True, text=True, timeout=60.0, check=False,
    )
    if pull_proc.returncode != 0:
        err = (pull_proc.stderr or pull_proc.stdout or "git pull --ff-only failed").strip()
        return {
            "success": False,
            "mode": "dev_symlink",
            "status": "error",
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "message": f"Clean checkout pull failed: {err}",
        }

    with tempfile.TemporaryDirectory() as tmpdir:
        wheel_path = build_frozen_wheel(checkout_dir, Path(tmpdir))
        uv_bin = shutil.which("uv") or (str(Path.home() / ".local" / "bin" / "uv") if (Path.home() / ".local" / "bin" / "uv").is_file() else None)
        if uv_bin:
            inst_proc = subprocess.run(
                [uv_bin, "tool", "install", "--force", str(wheel_path)],
                capture_output=True, text=True, timeout=120.0, check=False,
            )
            if inst_proc.returncode != 0:
                err = (inst_proc.stderr or inst_proc.stdout or "").strip()
                return {
                    "success": False,
                    "mode": "dev_symlink",
                    "status": "error",
                    "checkout_dir": str(checkout_dir),
                    "message": f"Local wheel install failed: {err}",
                }

    installer = PluginInstaller(source_dir=checkout_dir)
    deliv = installer.install(mode=DeliveryMode.SYMLINK, all_surfaces=True)
    if not no_restart and sys.platform.startswith("linux"):
        from harness.telemetry.sync.systemd import try_restart_service

        try_restart_service()

    doctor_summary = _run_post_upgrade_doctor()
    return {
        "success": deliv.success,
        "mode": "dev_symlink",
        "status": "upgraded" if deliv.success else "error",
        "installed_version": __version__,
        "checkout_dir": str(checkout_dir),
        "surfaces_synced": len(deliv.surfaces_synced),
        "doctor": doctor_summary,
        "message": f"Updated dev symlink checkout at {checkout_dir} and synced surfaces.",
    }


def upgrade_cloned_plugins(
    config_dir: Optional[Path | str] = None,
    *,
    check: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Audit or fast-forward pull clean git-cloned Antigravity plugins under <config_dir>/plugins/*."""
    audit = check_cloned_plugins(config_dir=config_dir, fetch=True)
    results: List[Dict[str, Any]] = []
    has_errors = False

    for entry in audit.get("plugins", []):
        item = dict(entry)
        if check or dry_run:
            item["action"] = "check" if check else "dry_run"
        elif entry.get("dirty"):
            item["action"] = "skipped_dirty"
        elif not entry.get("upstream"):
            item["action"] = "skipped_no_upstream"
        elif int(entry.get("behind") or 0) == 0:
            item["action"] = "up_to_date"
        else:
            proc = subprocess.run(
                ["git", "-C", entry["path"], "pull", "--ff-only"],
                capture_output=True, text=True, timeout=60.0, check=False,
            )
            if proc.returncode == 0:
                item["action"] = "updated"
                item["behind"] = 0
            else:
                item["action"] = "error"
                item["error"] = (proc.stderr or proc.stdout or "git pull --ff-only failed").strip()
                has_errors = True
        results.append(item)

    return {
        "success": not has_errors,
        "plugins_dir": audit.get("plugins_dir"),
        "cloned_count": audit.get("cloned_count", 0),
        "behind_count": audit.get("behind_count", 0),
        "dirty_count": audit.get("dirty_count", 0),
        "results": results,
    }


def run_upgrade(
    *,
    check: bool = False,
    channel: str = "auto",
    target_version: Optional[str] = None,
    plugins: bool = False,
    dry_run: bool = False,
    no_restart: bool = False,
    plugin_dir: Optional[Path] = None,
    config_dir: Optional[Path | str] = None,
    repo: str = GITHUB_REPO,
) -> Dict[str, Any]:
    """Execute self-upgrade (dev symlink guard or GitHub release SHA256 wheel) and optional plugin updates."""
    dev_checkout = detect_dev_symlink_checkout(plugin_dir=plugin_dir)
    if dev_checkout is not None and not target_version:
        result = upgrade_dev_checkout(
            dev_checkout, check=check, dry_run=dry_run, no_restart=no_restart
        )
    else:
        releases = fetch_github_releases(repo=repo)
        selected, eff_channel = select_target_release(
            releases, __version__, channel=channel, target_version=target_version
        )
        if selected is None and target_version:
            selected = fetch_github_release_by_tag(target_version, repo=repo)
        if selected is None:
            if target_version:
                result = {
                    "success": False,
                    "mode": "release",
                    "status": "not_found",
                    "installed_version": __version__,
                    "channel": eff_channel,
                    "message": f"Release '{target_version}' not found on {repo}.",
                }
            else:
                result = {
                    "success": True,
                    "mode": "release",
                    "status": "up_to_date",
                    "installed_version": __version__,
                    "channel": eff_channel,
                    "update_available": False,
                    "message": f"No newer releases found for channel '{eff_channel}'.",
                }
        else:
            tag = str(selected.get("tag_name") or "").strip()
            target_ver = tag.lstrip("vV")
            cur_parsed = parse_semver_version(__version__)
            tgt_parsed = parse_semver_version(tag)
            update_available = bool(
                target_version
                or (cur_parsed is not None and tgt_parsed is not None and tgt_parsed[:2] > cur_parsed[:2])
            )
            if check or not update_available:
                result = {
                    "success": True,
                    "mode": "release",
                    "status": "update_available" if update_available else "up_to_date",
                    "installed_version": __version__,
                    "target_version": target_ver,
                    "tag": tag,
                    "channel": eff_channel,
                    "update_available": update_available,
                    "message": (
                        f"Update available: {__version__} -> {target_ver} (channel={eff_channel})."
                        if update_available
                        else f"Already up to date ({__version__}, channel={eff_channel})."
                    ),
                }
            elif dry_run:
                wheel_asset, sums_asset = _find_release_assets(selected)
                result = {
                    "success": True,
                    "mode": "release",
                    "status": "dry_run",
                    "installed_version": __version__,
                    "target_version": target_ver,
                    "tag": tag,
                    "channel": eff_channel,
                    "wheel_asset": wheel_asset.get("name"),
                    "checksum_asset": sums_asset.get("name"),
                    "message": f"Dry-run: would verify {sums_asset.get('name')} and install {wheel_asset.get('name')}.",
                }
            else:
                with tempfile.TemporaryDirectory() as tmpdir:
                    wheel_path, sha256_hex = download_and_verify_wheel(selected, Path(tmpdir))
                    agyis_bin, doctor_summary = _install_wheel_and_sync(
                        wheel_path, no_restart=no_restart
                    )
                result = {
                    "success": True,
                    "mode": "release",
                    "status": "upgraded",
                    "installed_version": __version__,
                    "target_version": target_ver,
                    "tag": tag,
                    "channel": eff_channel,
                    "wheel_name": wheel_path.name,
                    "sha256": sha256_hex,
                    "agyis_bin": agyis_bin,
                    "doctor": doctor_summary,
                    "message": f"Upgraded agyis-harness {__version__} -> {target_ver} (SHA256 verified).",
                }

    if plugins:
        plug_res = upgrade_cloned_plugins(config_dir=config_dir, check=check, dry_run=dry_run)
        result["plugins"] = plug_res
        if not plug_res.get("success", True):
            result["success"] = False
    return result


__all__ = [
    "GITHUB_RELEASES_API",
    "GITHUB_REPO",
    "VALID_CHANNELS",
    "detect_dev_symlink_checkout",
    "download_and_verify_wheel",
    "fetch_github_release_by_tag",
    "fetch_github_releases",
    "parse_semver_version",
    "parse_sha256sums",
    "resolve_effective_channel",
    "run_upgrade",
    "select_target_release",
    "upgrade_cloned_plugins",
    "upgrade_dev_checkout",
    "verify_wheel_sha256",
]
