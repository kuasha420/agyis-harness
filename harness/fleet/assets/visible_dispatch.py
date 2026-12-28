# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Remote stdin-driven visible dispatch helper executed via `python3 -s -c` over SSH."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request


def main() -> int:
    payload = json.loads(sys.stdin.read())
    prompt = str(payload.get("prompt") or "")
    title = str(payload.get("title") or "Fleet Dispatch")
    addr = str(payload.get("ls_address") or os.environ.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf = str(os.environ.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()

    if addr and csrf:
        base = addr if addr.startswith(("http://", "https://")) else f"http://{addr}"
        url = f"{base.rstrip('/')}/product.v1.ConversationService/CreateConversation"
        body_obj: dict[str, object] = {"title": title, "prompt": [{"text": prompt}]}
        if payload.get("model"):
            body_obj["model"] = payload["model"]
        if payload.get("tags"):
            body_obj["tags"] = payload["tags"]
        req = urllib.request.Request(
            url,
            data=json.dumps(body_obj).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": csrf,
            },
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=10) as resp:
                sys.stdout.write(resp.read().decode("utf-8", errors="replace"))
                return 0
        except (urllib.error.URLError, OSError):
            pass

    agentapi_bin = (os.environ.get("ANTIGRAVITY_AGENTAPI_EXE") or "").strip() or shutil.which("agentapi")
    if not agentapi_bin:
        env_home = (os.environ.get("HOME") or "").strip()
        if env_home:
            for _rel in (".gemini/antigravity/bin/agentapi", ".local/bin/agentapi"):
                _cand = os.path.join(env_home, _rel)
                if os.path.isfile(_cand) and os.access(_cand, os.X_OK):
                    agentapi_bin = _cand
                    break
    if agentapi_bin:
        proc = subprocess.run(
            [agentapi_bin, "new-conversation", "--", prompt],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            sys.stdout.write(proc.stdout)
            return 0
        combined_err = f"{proc.stderr or ''}\n{proc.stdout or ''}".lower()
        if proc.stderr:
            sys.stderr.write(proc.stderr)
        if any(tok in combined_err for tok in ("connection refused", "ls_address", "csrf", "is not set", "no active", "failed to connect")):
            if "no_active_ls" not in combined_err:
                sys.stderr.write("NO_ACTIVE_LS\n")
            return 42
        return proc.returncode

    sys.stderr.write("NO_ACTIVE_LS\n")
    return 42


if __name__ == "__main__":
    raise SystemExit(main())
