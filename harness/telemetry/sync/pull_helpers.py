# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
HTTP fetch, query-parameter, dry-run, and pagination helpers for telemetry sync pull.
Leaf module imported by ``harness.telemetry.sync.pull``.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional, Tuple
import urllib.error
import urllib.parse
import urllib.request

from harness.telemetry.sync.client import get_darwin_ssl_context


def fetch_pull_page(
    endpoint_clean: str,
    query_str: str,
    headers: Dict[str, str],
    eff_backoff: float,
) -> Dict[str, Any]:
    """Fetches a single pull page with /delta fallback and transient retry backoff."""
    primary_url = f"{endpoint_clean}/api/v1/sync/pull?{query_str}"
    req = urllib.request.Request(primary_url, headers=headers, method="GET")
    ctx = get_darwin_ssl_context()
    urlopen_kwargs: Dict[str, Any] = {"timeout": 30.0}
    if ctx is not None:
        urlopen_kwargs["context"] = ctx
    max_attempts = 3
    body = ""
    for attempt in range(max_attempts):
        try:
            try:
                with urllib.request.urlopen(req, **urlopen_kwargs) as resp:
                    body = resp.read().decode("utf-8")
                break
            except urllib.error.HTTPError as err:
                if err.code == 404:
                    fallback_url = f"{endpoint_clean}/api/v1/telemetry/delta?{query_str}"
                    req_fb = urllib.request.Request(fallback_url, headers=headers, method="GET")
                    with urllib.request.urlopen(req_fb, **urlopen_kwargs) as resp:
                        body = resp.read().decode("utf-8")
                    break
                raise
        except urllib.error.HTTPError as err:
            if err.code in (502, 503, 504) and attempt < max_attempts - 1:
                if eff_backoff > 0:
                    time.sleep(eff_backoff)
                continue
            raise
        except urllib.error.URLError:
            if attempt < max_attempts - 1:
                if eff_backoff > 0:
                    time.sleep(eff_backoff)
                continue
            raise
    return json.loads(body)


def build_pull_query_params(
    limit: int,
    since: str,
    after_seq: Optional[int],
    cursor: Optional[str],
    offset: int,
    started_with_after_seq: bool,
    all_devs: bool,
    include_self: bool,
    developer: Optional[str],
    machine: Optional[str],
) -> str:
    """Encodes query string parameters for a telemetry sync pull request."""
    params: List[str] = [f"limit={limit}"]
    if started_with_after_seq and after_seq is not None:
        params.append(f"after_seq={after_seq}")
        params.append("offset=0")
    elif cursor:
        params.append(f"cursor={urllib.parse.quote(cursor)}")
        params.append("offset=0")
    else:
        params.append(f"since={urllib.parse.quote(str(since))}")
        params.append(f"offset={offset}")

    if all_devs:
        params.append("all_developers=true")
    if include_self:
        params.append("include_self=true")
    if developer:
        params.append(f"developer={urllib.parse.quote(str(developer))}")
    if machine:
        params.append(f"machine={urllib.parse.quote(str(machine))}")
    return "&".join(params)


def build_dry_run_summary(
    endpoint_clean: str,
    headers: Dict[str, str],
    eff_backoff: float,
    since: str,
    after_seq: Optional[int],
    scope_key: str,
    all_devs: bool,
    include_self: bool,
    developer: Optional[str],
    machine: Optional[str],
) -> Dict[str, Any]:
    """Executes a 1-row probe for dry_run pull and formats the summary dictionary."""
    query_str = build_pull_query_params(
        limit=1,
        since=since,
        after_seq=after_seq,
        cursor=None,
        offset=0,
        started_with_after_seq=after_seq is not None and after_seq >= 0,
        all_devs=all_devs,
        include_self=include_self,
        developer=developer,
        machine=machine,
    )
    data = fetch_pull_page(endpoint_clean, query_str, headers, eff_backoff)
    total_matching = data.get("total_matching")
    if total_matching is None:
        total_matching = len(data.get("sessions", []))
    return {
        "status": "dry_run",
        "sessions_pulled": total_matching,
        "sessions_to_pull": total_matching,
        "steps_pulled": 0,
        "tool_calls_pulled": 0,
        "user_interventions_pulled": 0,
        "sessions_inserted": 0,
        "steps_inserted": 0,
        "tool_calls_inserted": 0,
        "user_interventions_inserted": 0,
        "since": since,
        "scope_key": scope_key,
        "dry_run": True,
    }


def advance_pull_cursor(
    data: Dict[str, Any],
    started_with_after_seq: bool,
    after_seq: Optional[int],
    cursor: Optional[str],
    offset: int,
    max_seq: int,
    pulled_sessions_len: int,
    batch_limit: int,
) -> Tuple[bool, Optional[int], Optional[str], int]:
    """Computes next pagination state; returns (should_continue, after_seq, cursor, offset)."""
    resp_next_seq = data.get("next_after_seq")
    resp_next_cursor = data.get("next_cursor")
    if started_with_after_seq:
        if isinstance(resp_next_seq, int) and resp_next_seq > (after_seq or 0):
            return True, resp_next_seq, cursor, offset
        if max_seq > (after_seq or 0):
            return True, max_seq, cursor, offset
        return False, after_seq, cursor, offset
    if isinstance(resp_next_cursor, str) and resp_next_cursor and resp_next_cursor != cursor:
        return True, after_seq, resp_next_cursor, offset
    if pulled_sessions_len >= batch_limit and pulled_sessions_len > 0:
        return True, after_seq, cursor, offset + pulled_sessions_len
    return False, after_seq, cursor, offset
