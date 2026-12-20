# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Authentication and Authorization Module for Agyis Telemetry Hub (ADR-030).

Verifies GitHub Personal Access Tokens (PAT) against GitHub API for organization
membership (``AGYIS_GITHUB_ORG``), with bounded LRU token caching and hermetic test mode.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import os
import threading
import time
from typing import Dict, Optional, Sequence, Tuple
import urllib.error
import urllib.request

from server import __version__


@dataclass
class AuthResult:
    """Result of GitHub PAT verification."""
    authenticated: bool
    username: Optional[str] = None
    org: Optional[str] = None
    status_code: int = 200
    error: Optional[str] = None


LEGACY_ENV_RENAMES: Dict[str, str] = {
    "PSL_GITHUB_ORG": "AGYIS_GITHUB_ORG",
    "PSL_GITHUB_TEAM": "AGYIS_GITHUB_TEAM",
    "PSL_CORS_ORIGINS": "AGYIS_CORS_ORIGINS",
    "PSL_AUTH_CACHE_MAX_ENTRIES": "AGYIS_AUTH_CACHE_MAX_ENTRIES",
    "PSL_HUB_TEST_AUTH": "AGYIS_HUB_TEST_AUTH",
}


def validate_legacy_env(keys: Optional[Sequence[str]] = None) -> None:
    """Fail fast when a legacy PSL_* variable is set without its AGYIS_* replacement."""
    check_keys = keys if keys is not None else tuple(LEGACY_ENV_RENAMES.keys())
    for legacy in check_keys:
        replacement = LEGACY_ENV_RENAMES[legacy]
        if (os.environ.get(legacy) or "").strip() and not (os.environ.get(replacement) or "").strip():
            raise RuntimeError(
                f"Legacy environment variable '{legacy}' is no longer supported; "
                f"migrate to '{replacement}' (no silent fallback)."
            )


def _resolve_max_token_cache_entries() -> int:
    validate_legacy_env(("PSL_AUTH_CACHE_MAX_ENTRIES",))
    return max(1, int(os.environ.get("AGYIS_AUTH_CACHE_MAX_ENTRIES", "1024")))


# Thread-safe bounded LRU in-memory cache: token_hash -> (expiry_timestamp, AuthResult)
_TOKEN_CACHE: "OrderedDict[str, Tuple[float, AuthResult]]" = OrderedDict()
_CACHE_LOCK = threading.Lock()
CACHE_TTL_SECONDS = 300.0
MAX_TOKEN_CACHE_ENTRIES = _resolve_max_token_cache_entries()


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _cache_get(token_key: str, now: float) -> Optional[AuthResult]:
    with _CACHE_LOCK:
        entry = _TOKEN_CACHE.get(token_key)
        if entry is None:
            return None
        expires_at, cached_res = entry
        if now < expires_at:
            _TOKEN_CACHE.move_to_end(token_key)
            return cached_res
        del _TOKEN_CACHE[token_key]
        return None


def _cache_put(token_key: str, expires_at: float, result: AuthResult, now: Optional[float] = None) -> None:
    cur_now = time.time() if now is None else now
    with _CACHE_LOCK:
        expired = [k for k, (exp, _) in _TOKEN_CACHE.items() if exp <= cur_now]
        for k in expired:
            del _TOKEN_CACHE[k]
        if token_key in _TOKEN_CACHE:
            _TOKEN_CACHE.move_to_end(token_key)
        _TOKEN_CACHE[token_key] = (expires_at, result)
        while len(_TOKEN_CACHE) > MAX_TOKEN_CACHE_ENTRIES:
            _TOKEN_CACHE.popitem(last=False)


def clear_auth_cache() -> None:
    """Clears the token verification cache."""
    with _CACHE_LOCK:
        _TOKEN_CACHE.clear()


def verify_github_token(token: Optional[str]) -> AuthResult:
    """Verifies a GitHub token against GitHub API and checks organization membership."""
    validate_legacy_env(
        ("PSL_GITHUB_ORG", "PSL_GITHUB_TEAM", "PSL_AUTH_CACHE_MAX_ENTRIES", "PSL_HUB_TEST_AUTH")
    )
    if not token or not token.strip():
        return AuthResult(
            authenticated=False,
            status_code=401,
            error="Missing or empty authentication token",
        )

    token_clean = token.strip()
    if token_clean.lower().startswith("bearer "):
        token_clean = token_clean[7:].strip()

    org = os.environ.get("AGYIS_GITHUB_ORG", "").strip()
    if not org:
        return AuthResult(
            authenticated=False,
            status_code=503,
            org="",
            error="Server misconfigured: AGYIS_GITHUB_ORG is not set",
        )
    team = os.environ.get("AGYIS_GITHUB_TEAM")

    # 1. Hermetic test bypass mode
    if os.environ.get("AGYIS_HUB_TEST_AUTH") == "1":
        if token_clean in ("invalid-token", "expired-token", ""):
            return AuthResult(
                authenticated=False,
                status_code=401,
                org=org,
                error="Invalid or expired GitHub token",
            )
        if token_clean in ("forbidden-token", "non-member-token"):
            return AuthResult(
                authenticated=False,
                username="external-user",
                status_code=403,
                org=org,
                error=f"User is not an authorized member of organization '{org}'",
            )
        if token_clean in ("team-forbidden-token",):
            return AuthResult(
                authenticated=False,
                username="team-forbidden-user",
                status_code=403,
                org=org,
                error=f"User is not an authorized member of team '{team}'",
            )

        username = "test-user"
        if token_clean.startswith("test-token-"):
            username = token_clean[len("test-token-"):]
        return AuthResult(
            authenticated=True,
            username=username,
            org=org,
            status_code=200,
        )

    # 2. Check token cache
    token_key = _hash_token(token_clean)
    now = time.time()
    cached_res = _cache_get(token_key, now)
    if cached_res is not None:
        return cached_res

    # 3. Query GitHub API: User Profile (/user)
    headers = {
        "Authorization": f"Bearer {token_clean}",
        "Accept": "application/vnd.github+json",
        "User-Agent": f"Agyis-Telemetry-Hub/{__version__}",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    req_user = urllib.request.Request("https://api.github.com/user", headers=headers, method="GET")

    try:
        with urllib.request.urlopen(req_user, timeout=10.0) as resp:
            user_data = json.loads(resp.read().decode("utf-8"))
            username = user_data.get("login")
            if not username:
                return AuthResult(
                    authenticated=False,
                    status_code=401,
                    org=org,
                    error="Unable to retrieve username from GitHub profile",
                )
    except urllib.error.HTTPError as err:
        if err.code == 401:
            res = AuthResult(
                authenticated=False,
                status_code=401,
                org=org,
                error="Invalid or expired GitHub token",
            )
            _cache_put(token_key, now + 60.0, res, now=now)
            return res
        return AuthResult(
            authenticated=False,
            status_code=err.code,
            org=org,
            error=f"GitHub API user error: {err.reason}",
        )
    except Exception as exc:
        return AuthResult(
            authenticated=False,
            status_code=500,
            org=org,
            error=f"GitHub API connection failure: {exc}",
        )

    # 4. Query GitHub API: Organization Membership (/orgs/{org}/members/{username})
    org_url = f"https://api.github.com/orgs/{org}/members/{username}"
    req_org = urllib.request.Request(org_url, headers=headers, method="GET")

    try:
        with urllib.request.urlopen(req_org, timeout=10.0) as resp:
            # 204 No Content indicates the user is a member
            pass
    except urllib.error.HTTPError as err:
        if err.code in (404, 302):
            res = AuthResult(
                authenticated=False,
                username=username,
                status_code=403,
                org=org,
                error=f"User '{username}' is not an authorized member of organization '{org}'",
            )
            _cache_put(token_key, now + CACHE_TTL_SECONDS, res, now=now)
            return res
        return AuthResult(
            authenticated=False,
            username=username,
            status_code=err.code,
            org=org,
            error=f"GitHub organization membership verification error: {err.reason}",
        )

    # 5. Optional Team Check
    if team:
        team_url = f"https://api.github.com/orgs/{org}/teams/{team}/memberships/{username}"
        req_team = urllib.request.Request(team_url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req_team, timeout=10.0) as resp:
                team_data = json.loads(resp.read().decode("utf-8"))
                if team_data.get("state") != "active":
                    res = AuthResult(
                        authenticated=False,
                        username=username,
                        status_code=403,
                        org=org,
                        error=f"User '{username}' is not active in team '{team}'",
                    )
                    _cache_put(token_key, now + CACHE_TTL_SECONDS, res, now=now)
                    return res
        except urllib.error.HTTPError as err:
            res = AuthResult(
                authenticated=False,
                username=username,
                status_code=403,
                org=org,
                error=f"User '{username}' is not a member of team '{team}': {err.reason}",
            )
            _cache_put(token_key, now + CACHE_TTL_SECONDS, res, now=now)
            return res

    # 6. Verification Succeeded
    success_res = AuthResult(
        authenticated=True,
        username=username,
        org=org,
        status_code=200,
    )
    _cache_put(token_key, now + CACHE_TTL_SECONDS, success_res, now=now)
    return success_res
