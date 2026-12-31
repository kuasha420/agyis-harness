# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Authentication and HTTP client utilities for telemetry sync (ADR-030).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import ssl
import sys
from typing import Any, Dict, Optional
import urllib.error
import urllib.parse
import urllib.request

from harness import __version__
from harness.telemetry import config

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_DARWIN_CA_BUNDLE = "/etc/ssl/cert.pem"


def get_darwin_ssl_context() -> Optional[ssl.SSLContext]:
    """Return an SSLContext using macOS system CAs when no default CA bundle exists.

    Returns ``None`` outside Darwin, when ``SSL_CERT_FILE`` is explicitly set,
    when ``ssl.get_default_verify_paths().cafile`` already points to an existing
    file, or when ``/etc/ssl/cert.pem`` does not exist so callers can omit
    ``context=`` and preserve stdlib/mock call signatures.
    """
    if sys.platform != "darwin":
        return None
    if os.environ.get("SSL_CERT_FILE", "").strip():
        return None
    default_paths = ssl.get_default_verify_paths()
    if default_paths.cafile and Path(default_paths.cafile).is_file():
        return None
    if not Path(_DARWIN_CA_BUNDLE).is_file():
        return None
    return ssl.create_default_context(cafile=_DARWIN_CA_BUNDLE)


def validate_sync_endpoint(endpoint: str) -> str:
    """Validates telemetry sync endpoint, requiring HTTPS for non-loopback hosts.

    Prevents transmitting GitHub PATs / Bearer tokens in plaintext over remote HTTP.
    """
    cleaned = str(endpoint or "").strip().rstrip("/")
    if not cleaned:
        raise ValueError("Sync endpoint required for telemetry sync.")
    parsed = urllib.parse.urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        raise ValueError(
            f"Invalid telemetry sync endpoint '{endpoint}': must be a valid http(s) URL."
        )
    if scheme == "http" and host not in _LOOPBACK_HOSTS:
        raise ValueError(
            f"Insecure telemetry sync endpoint '{endpoint}': HTTPS is required for "
            "non-loopback hosts when transmitting authentication tokens."
        )
    return cleaned


def verify_auth_token(
    endpoint: Optional[str] = None,
    token: Optional[str] = None,
) -> Dict[str, Any]:
    """Verifies GitHub PAT against the centralized telemetry hub (/api/v1/auth/verify)."""
    resolved_endpoint = endpoint or config.get_sync_endpoint()
    resolved_token = token or config.get_auth_token()

    if not resolved_endpoint:
        raise ValueError("Sync endpoint required for token verification.")
    if not resolved_token:
        raise ValueError("Authentication token required for token verification.")

    endpoint_clean = validate_sync_endpoint(resolved_endpoint)
    url = f"{endpoint_clean}/api/v1/auth/verify"
    payload = json.dumps({"token": resolved_token}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Authorization": f"Bearer {resolved_token}",
            "Content-Type": "application/json",
            "User-Agent": f"agyis-harness/{__version__}",
        },
        method="POST",
    )

    ctx = get_darwin_ssl_context()
    urlopen_kwargs: Dict[str, Any] = {"timeout": 10}
    if ctx is not None:
        urlopen_kwargs["context"] = ctx
    try:
        with urllib.request.urlopen(req, **urlopen_kwargs) as resp:
            data = resp.read().decode("utf-8")
            return json.loads(data)
    except urllib.error.HTTPError as err:
        err_body = ""
        try:
            err_body = err.read().decode("utf-8", errors="replace")
        except (OSError, UnicodeDecodeError):
            err_body = ""
        raise ValueError(
            f"Token verification failed (HTTP {err.code}): {err_body or err.reason}"
        ) from err
    except urllib.error.URLError as err:
        raise ConnectionError(
            f"Failed to connect to telemetry hub at {url}: {err.reason}"
        ) from err


def probe_hub_capabilities(
    endpoint: Optional[str] = None,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    """Probes GET /api/v1/health to inspect remote hub schema version and ADR-030 capabilities.

    Non-fatal and zero-auth: returns ``reachable=False`` on network/parse failures
    so sync operations are never blocked by health probe issues.
    """
    resolved_endpoint = endpoint or config.get_sync_endpoint()
    if not resolved_endpoint:
        return {
            "reachable": False,
            "endpoint": None,
            "version": None,
            "schema_version": None,
            "capabilities": [],
            "adr030_ready": False,
            "warnings": [],
            "error": "No sync endpoint configured",
        }

    try:
        endpoint_clean = validate_sync_endpoint(resolved_endpoint)
    except ValueError as exc:
        return {
            "reachable": False,
            "endpoint": str(resolved_endpoint),
            "version": None,
            "schema_version": None,
            "capabilities": [],
            "adr030_ready": False,
            "warnings": [],
            "error": str(exc),
        }

    url = f"{endpoint_clean}/api/v1/health"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": f"agyis-harness/{__version__}",
        },
        method="GET",
    )

    ctx = get_darwin_ssl_context()
    urlopen_kwargs: Dict[str, Any] = {"timeout": timeout}
    if ctx is not None:
        urlopen_kwargs["context"] = ctx
    try:
        with urllib.request.urlopen(req, **urlopen_kwargs) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError, json.JSONDecodeError) as exc:
        return {
            "reachable": False,
            "endpoint": endpoint_clean,
            "version": None,
            "schema_version": None,
            "capabilities": [],
            "adr030_ready": False,
            "warnings": [],
            "error": str(exc),
        }

    if not isinstance(data, dict):
        data = {}

    version = data.get("version")
    raw_sv = data.get("schema_version")
    try:
        schema_version = int(raw_sv) if raw_sv is not None else 1
    except (TypeError, ValueError):
        schema_version = 1

    raw_caps = data.get("capabilities")
    capabilities = [str(c) for c in raw_caps] if isinstance(raw_caps, list) else []

    warnings: list[str] = []
    if schema_version < 2:
        warnings.append(
            f"Hub reports schema_version={schema_version} (expected >= 2)."
        )
    if "server_seq_cursor" not in capabilities:
        warnings.append(
            "Hub does not advertise 'server_seq_cursor' capability; pulls may fall back to full re-pulls."
        )

    return {
        "reachable": True,
        "endpoint": endpoint_clean,
        "version": version,
        "schema_version": schema_version,
        "capabilities": capabilities,
        "adr030_ready": schema_version >= 2 and "server_seq_cursor" in capabilities,
        "warnings": warnings,
    }
