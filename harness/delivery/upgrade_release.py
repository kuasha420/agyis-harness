# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
GitHub Release SemVer resolution, bounded HTTP fetch, and fail-closed SHA256 verification.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple
import urllib.error
import urllib.parse
import urllib.request

from harness import __version__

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


def _require_https_url(url: str) -> str:
    """Validate that an outbound download/API URL uses explicit https:// with a non-empty host."""
    cleaned = str(url or "").strip()
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise RuntimeError(f"Refusing non-HTTPS release asset URL: '{cleaned}'.")
    return cleaned


def _github_get_bytes(url: str, *, accept: str, max_bytes: int, timeout: float) -> bytes:
    """Perform bounded HTTPS GET request with clean headers and timeout."""
    safe_url = _require_https_url(url)
    req = urllib.request.Request(
        safe_url,
        headers={
            "Accept": accept,
            "User-Agent": f"agyis-harness/{__version__}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise RuntimeError(f"Download from {safe_url} exceeded {max_bytes} byte safety limit.")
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
    sums_url = _require_https_url(str(sums_asset["browser_download_url"]))
    sums_bytes = _github_get_bytes(
        sums_url,
        accept="application/octet-stream",
        max_bytes=MAX_CHECKSUMS_BYTES,
        timeout=timeout,
    )
    sums_text = sums_bytes.decode("utf-8", errors="replace")
    wheel_name = Path(str(wheel_asset["name"])).name
    wheel_url = _require_https_url(str(wheel_asset["browser_download_url"]))
    wheel_bytes = _github_get_bytes(
        wheel_url,
        accept="application/octet-stream",
        max_bytes=MAX_WHEEL_BYTES,
        timeout=timeout,
    )
    wheel_path = dest_dir / wheel_name
    wheel_path.write_bytes(wheel_bytes)
    digest = verify_wheel_sha256(wheel_path, sums_text)
    return wheel_path, digest
