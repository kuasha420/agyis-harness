# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""CLI subparsers & handlers for `agyis fleet onboard` and `agyis fleet node`."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional

from harness.fleet.manifest import FleetManifestError, _ALIAS_RE, load_manifest, resolve_manifest_path
from harness.fleet.node_onboarding import (
    discover_ssh_candidates,
    ensure_manifest_with_anchor,
    list_fleet_nodes,
    parse_target_endpoint,
    probe_candidates_parallel,
    refresh_fleet_nodes,
    remove_fleet_node,
    set_fleet_node_enabled,
    upsert_fleet_node,
)
from harness.utils import theme


def _emit_json(payload: Dict[str, Any], ok: bool = True) -> int:
    print(json.dumps(payload, indent=2))
    return 0 if ok else 1


def _can_prompt(args: argparse.Namespace) -> bool:
    if getattr(args, "json", False) or getattr(args, "yes", False) or getattr(args, "dry_run", False):
        return False
    return bool(sys.stdin is not None and sys.stdin.isatty())


def _format_candidate_row(idx: int, cand: Dict[str, Any]) -> str:
    alias = str(cand.get("alias") or "?")
    host = str(cand.get("ssh_host") or alias)
    src = str(cand.get("source") or "ssh")
    reg = " [registered]" if cand.get("already_registered") else ""
    if "reachable" not in cand:
        return f"  [{idx:2d}] {alias:<16} {host:<24} ({src}){reg}"
    if not cand.get("reachable"):
        err = str(cand.get("error") or "unreachable")[:36]
        return f"  [{idx:2d}] {alias:<16} {host:<24} ({src}) OFFLINE: {err}{reg}"
    os_arch = f"{cand.get('os_name') or '?'}/{cand.get('arch') or '?'}"
    ram_mb = cand.get("ram_total_mb")
    ram_txt = f"{round(ram_mb / 1024)}G" if isinstance(ram_mb, (int, float)) and ram_mb > 0 else "?"
    agy_txt = "agy" if cand.get("agy_cli_available") else "no-agy"
    agyis_txt = "agyis" if cand.get("agyis_cli_available") else "no-agyis"
    role = str(cand.get("recommended_role") or "worker")
    return f"  [{idx:2d}] {alias:<16} {host:<24} {os_arch:<13} RAM:{ram_txt:<4} {agy_txt}/{agyis_txt:<8} role={role}{reg}"


def interactive_select_candidates(
    candidates: List[Dict[str, Any]],
    *,
    input_stream: Optional[Any] = None,
    output_stream: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """Interactively select discovered nodes or enter a direct ``user@host`` target."""
    out = output_stream if output_stream is not None else sys.stdout
    inp = input_stream if input_stream is not None else sys.stdin

    if candidates:
        out.write(f"\nDiscovered Fleet Node Candidates ({len(candidates)} found):\n")
        out.write(theme.rule("━", stream=out) + "\n")
        for idx, cand in enumerate(candidates, 1):
            out.write(_format_candidate_row(idx, cand) + "\n")
        out.write(theme.rule("━", stream=out) + "\n")
        out.write("Select nodes to join (e.g. '1,2', 'all' [default], 'none'/'q', or enter user@host): ")
    else:
        out.write("\nNo SSH/Tailscale node candidates discovered.\nEnter a target endpoint (e.g. user@host or user@host:2222), or 'q' to cancel: ")
    out.flush()

    raw_input = inp.readline()
    if raw_input is None:
        return []
    ans = raw_input.strip()

    if ans.lower() in ("none", "n", "q", "quit", "abort", "0"):
        return []

    if not ans or ans.lower() in ("all", "a", "*"):
        return list(candidates)

    tokens = [t for t in re.split(r"[,;\s]+", ans) if t]
    selected: List[Dict[str, Any]] = []
    seen_keys: set[str] = set()
    for tok in tokens:
        if tok.isdigit():
            val = int(tok)
            if 1 <= val <= len(candidates):
                chosen = candidates[val - 1]
                key = str(chosen.get("alias") or chosen.get("ssh_host") or val)
                if key not in seen_keys:
                    seen_keys.add(key)
                    selected.append(chosen)
            else:
                out.write(f"Warning: Index {val} out of range (1..{len(candidates)}), ignored.\n")
            continue
        if "@" in tok or "=" in tok or ":" in tok or "." in tok or _ALIAS_RE.match(tok):
            try:
                alias, ssh_host, port, _role, _tags = parse_target_endpoint(tok)
            except FleetManifestError as exc:
                out.write(f"Warning: Invalid target '{tok}' ({exc}), ignored.\n")
                continue
            key = f"manual:{alias}:{ssh_host}"
            if key not in seen_keys:
                seen_keys.add(key)
                selected.append({
                    "alias": alias,
                    "ssh_host": ssh_host,
                    "port": port,
                    "source": "manual",
                    "direct_target": tok,
                    "already_registered": False,
                })
            continue
        out.write(f"Warning: Invalid token '{tok}' ignored.\n")
    out.flush()
    return selected


def register_node_fleet_subparsers(fleet_sub: argparse._SubParsersAction) -> None:
    """Register `onboard` and `node {discover,add,list,remove,enable,disable,refresh}`."""
    p_ob = fleet_sub.add_parser(
        "onboard",
        help="Auto-probe local anchor, discover SSH/Tailscale peers, and onboard nodes",
    )
    p_ob.add_argument("--yes", "-y", action="store_true", help="Non-interactive confirmation")
    p_ob.add_argument("--all", action="store_true", help="Onboard all discovered candidates")
    p_ob.add_argument("--hosts", help="Comma-separated candidate aliases or user@host targets")
    p_ob.add_argument("--ssh-config", help="Explicit SSH config path (default: ~/.ssh/config)")
    p_ob.add_argument("--include-forges", action="store_true", help="Include git forge hosts from SSH config")
    p_ob.add_argument("--no-tailscale", action="store_true", help="Skip Tailscale peer discovery")
    p_ob.add_argument("--no-probe", action="store_true", help="Skip live SSH probing")
    p_ob.add_argument("--discover-repos", action="store_true", help="Scan common workspace roots for git repos")
    p_ob.add_argument("--dry-run", action="store_true", help="Discover and probe without writing manifest")
    p_ob.add_argument("--manifest", help="Explicit fleet manifest path")
    p_ob.add_argument("--timeout", type=float, default=5.0, help="Per-node probe timeout seconds")
    p_ob.add_argument("--json", action="store_true", help="Output JSON")

    p_node = fleet_sub.add_parser(
        "node",
        help="Manage Ring 3 fleet nodes without editing fleet.json manually",
    )
    node_sub = p_node.add_subparsers(dest="fleet_node_cmd", title="node commands")

    p_disc = node_sub.add_parser("discover", help="Discover candidate peers from SSH config and Tailscale")
    p_disc.add_argument("--ssh-config", help="Explicit SSH config path")
    p_disc.add_argument("--include-forges", action="store_true", help="Include git forge hosts")
    p_disc.add_argument("--no-tailscale", action="store_true", help="Skip Tailscale peer discovery")
    p_disc.add_argument("--no-probe", action="store_true", help="Skip live SSH probing")
    p_disc.add_argument("--discover-repos", action="store_true", help="Scan common roots for git repos")
    p_disc.add_argument("--timeout", type=float, default=5.0, help="Per-node probe timeout seconds")
    p_disc.add_argument("--manifest", help="Explicit fleet manifest path")
    p_disc.add_argument("--json", action="store_true", help="Output JSON")

    p_add = node_sub.add_parser("add", help="Add or update a single fleet node")
    p_add.add_argument("target", nargs="?", help="Node alias, user@host[:port], or alias=host[:role[:tags]]")
    p_add.add_argument("--alias", help="Override node alias")
    p_add.add_argument("--role", help="Override node role (anchor|worker|compute|handheld|mobile_companion)")
    p_add.add_argument("--tags", help="Comma-separated hardware tags to merge")
    p_add.add_argument("--repo", action="append", default=[], help="Repo root path (repeatable)")
    p_add.add_argument("--port", type=int, help="SSH port override")
    p_add.add_argument("--discover-repos", action="store_true", help="Scan common roots for git repos")
    p_add.add_argument("--no-probe", action="store_true", help="Skip live SSH probing")
    p_add.add_argument("--yes", "-y", action="store_true", help="Non-interactive confirmation")
    p_add.add_argument("--dry-run", action="store_true", help="Preview node entry without writing")
    p_add.add_argument("--manifest", help="Explicit fleet manifest path")
    p_add.add_argument("--timeout", type=float, default=8.0, help="Probe timeout seconds")
    p_add.add_argument("--json", action="store_true", help="Output JSON")

    p_list = node_sub.add_parser("list", help="List configured fleet nodes")
    p_list.add_argument("--manifest", help="Explicit fleet manifest path")
    p_list.add_argument("--json", action="store_true", help="Output JSON")

    p_rm = node_sub.add_parser("remove", help="Remove a non-anchor fleet node")
    p_rm.add_argument("alias", help="Node alias to remove")
    p_rm.add_argument("--yes", "-y", action="store_true", help="Skip confirmation prompt")
    p_rm.add_argument("--manifest", help="Explicit fleet manifest path")
    p_rm.add_argument("--json", action="store_true", help="Output JSON")

    for act in ("enable", "disable"):
        p_t = node_sub.add_parser(act, help=f"{act.capitalize()} a fleet node")
        p_t.add_argument("alias", help=f"Node alias to {act}")
        p_t.add_argument("--manifest", help="Explicit fleet manifest path")
        p_t.add_argument("--json", action="store_true", help="Output JSON")

    p_ref = node_sub.add_parser("refresh", help="Re-probe node hardware/capabilities and merge tags")
    p_ref.add_argument("alias", nargs="?", help="Optional single node alias")
    p_ref.add_argument("--all", action="store_true", help="Refresh all enabled nodes")
    p_ref.add_argument("--discover-repos", action="store_true", help="Scan common roots for git repos")
    p_ref.add_argument("--manifest", help="Explicit fleet manifest path")
    p_ref.add_argument("--timeout", type=float, default=8.0, help="Probe timeout seconds")
    p_ref.add_argument("--json", action="store_true", help="Output JSON")


def _parse_csv_list(raw: Optional[str]) -> List[str]:
    if not raw:
        return []
    return [tok.strip() for tok in raw.split(",") if tok.strip()]


def _select_onboard_candidates(
    args: argparse.Namespace, candidates: List[Dict[str, Any]], manifest: Any,
) -> List[Dict[str, Any]]:
    hosts_filter = _parse_csv_list(args.hosts)
    if hosts_filter:
        by_alias = {str(c.get("alias") or "").lower(): c for c in candidates}
        by_host = {str(c.get("ssh_host") or "").lower(): c for c in candidates}
        selected: List[Dict[str, Any]] = []
        seen_sel: set[str] = set()
        for token in hosts_filter:
            low = token.lower()
            if low in by_alias:
                item = by_alias[low]
            elif low in by_host:
                item = by_host[low]
            else:
                alias, ssh_host, port, _r, _t = parse_target_endpoint(token)
                item = {"alias": alias, "ssh_host": ssh_host, "port": port, "source": "explicit", "direct_target": token}
            key = str(item.get("alias") or item.get("ssh_host") or low).lower()
            if key not in seen_sel:
                seen_sel.add(key)
                selected.append(item)
    elif args.all or args.dry_run:
        selected = list(candidates)
    elif _can_prompt(args):
        selected = interactive_select_candidates(candidates)
    else:
        selected = list(candidates) if args.yes else []

    local_ids = {n.alias.lower() for n in manifest.nodes if n.is_local} if manifest else set()
    if manifest and manifest.anchor:
        local_ids.add(manifest.anchor.lower())
    if not local_ids:
        return selected
    return [
        c for c in selected
        if str(c.get("alias") or "").lower() not in local_ids
        and str(c.get("ssh_host") or "").lower() not in local_ids
    ]


def _handle_onboard(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "json", False))
    dry_run = bool(getattr(args, "dry_run", False))
    do_probe = not bool(getattr(args, "no_probe", False))
    timeout = float(getattr(args, "timeout", 5.0))
    discover_repos = bool(getattr(args, "discover_repos", False))

    manifest_path = resolve_manifest_path(args.manifest)
    manifest_existed = manifest_path.is_file()
    manifest = load_manifest(manifest_path, missing_ok=True)
    created_manifest = False

    candidates = discover_ssh_candidates(
        ssh_config_path=args.ssh_config,
        include_tailscale=not bool(args.no_tailscale),
        include_forges=bool(args.include_forges),
        manifest=manifest,
    )
    if do_probe and candidates:
        candidates = probe_candidates_parallel(
            candidates, timeout=timeout, discover_repos=discover_repos
        )

    selected = _select_onboard_candidates(args, candidates, manifest)

    if not dry_run and selected:
        manifest_path, manifest, created_manifest = ensure_manifest_with_anchor(
            manifest_path=manifest_path, workspace_root=Path.cwd(), probe_local=do_probe,
        )

    results: List[Dict[str, Any]] = []
    for cand in selected:
        target = str(cand.get("direct_target") or cand.get("ssh_host") or cand.get("alias") or "")
        alias_override = None if cand.get("direct_target") else str(cand.get("alias") or "") or None
        port_override = cand.get("port") if isinstance(cand.get("port"), int) else None
        res = upsert_fleet_node(
            target, manifest_path=manifest_path, alias=alias_override, port=port_override,
            probe=not (cand.get("reachable") is not None or not do_probe),
            tags=list(cand.get("recommended_tags") or ()),
            recommended_role=str(cand.get("recommended_role") or "") or None,
            repo_roots=list(cand.get("discovered_repos") or ()), dry_run=dry_run, refresh_snapshot=False,
        )
        res["next_steps"] = list(cand.get("next_steps") or res.get("next_steps") or [])
        res["bootstrap_command"] = cand.get("bootstrap_command") or res.get("bootstrap_command")
        results.append(res)
    if not dry_run and do_probe and results:
        from harness.fleet.node_onboarding import _refresh_snapshot_safe
        _refresh_snapshot_safe(manifest_path)
    payload: Dict[str, Any] = {
        "ok": True, "dry_run": dry_run, "manifest_path": str(manifest_path),
        "manifest_created": created_manifest if not dry_run else (not manifest_existed),
        "candidate_count": len(candidates), "selected_count": len(selected),
        "candidates": candidates, "onboarded": results,
    }
    if as_json:
        return _emit_json(payload, ok=True)

    verb = "Planned" if dry_run else "Onboarded"
    print(theme.badge("PASS", f"{verb} {len(results)} node(s) -> {manifest_path} (mode 0600)."))
    for item in results:
        node = item["node"]
        print(f"  - {node['alias']} ({node['ssh_host']}) role={node['role']} tags={','.join(node['hardware_tags']) or 'none'}")
        for step in item.get("next_steps") or []:
            print(f"      next: {step}")
    return 0


def _handle_node_command(args: argparse.Namespace) -> int:
    node_cmd = getattr(args, "fleet_node_cmd", None)
    as_json = bool(getattr(args, "json", False))
    if not node_cmd:
        msg = "Usage: agyis fleet node <discover|add|list|remove|enable|disable|refresh>"
        if as_json:
            return _emit_json({"ok": False, "error": msg}, ok=False)
        sys.stderr.write(theme.badge("FAIL", msg, stream=sys.stderr) + "\n")
        return 1

    if node_cmd == "discover":
        cands = discover_ssh_candidates(
            ssh_config_path=args.ssh_config,
            include_tailscale=not bool(args.no_tailscale),
            include_forges=bool(args.include_forges),
            manifest_path=args.manifest,
        )
        if not args.no_probe and cands:
            cands = probe_candidates_parallel(
                cands, timeout=float(args.timeout), discover_repos=bool(args.discover_repos)
            )
        if as_json:
            return _emit_json({"ok": True, "count": len(cands), "candidates": cands}, ok=True)
        if not cands:
            print(theme.badge("PASS", "No candidate SSH/Tailscale peers discovered."))
            return 0
        for idx, cand in enumerate(cands, 1):
            print(_format_candidate_row(idx, cand))
        return 0

    if node_cmd == "add":
        target = args.target
        alias_opt = args.alias
        port_opt = args.port
        if not target:
            if not _can_prompt(args):
                raise ValueError("Missing <target>. Pass target explicitly in non-interactive mode.")
            cands = discover_ssh_candidates(manifest_path=args.manifest)
            picked = interactive_select_candidates(cands)
            if not picked:
                return _emit_json({"ok": True, "action": "cancelled"}, ok=True) if as_json else 0
            if len(picked) > 1:
                sys.stderr.write(theme.badge("WARN", f"`node add` accepts one target; using '{picked[0].get('alias') or picked[0].get('ssh_host')}' (use `agyis fleet onboard` for multi-node).", stream=sys.stderr) + "\n")
            first = picked[0]
            target = str(first.get("direct_target") or first.get("ssh_host") or first.get("alias"))
            if not alias_opt and not first.get("direct_target"):
                alias_opt = str(first.get("alias") or "") or None
            if port_opt is None and isinstance(first.get("port"), int):
                port_opt = int(first["port"])
        res = upsert_fleet_node(
            target,
            manifest_path=args.manifest,
            alias=alias_opt,
            role=args.role,
            tags=_parse_csv_list(args.tags),
            repo_roots=list(args.repo or ()),
            port=port_opt,
            probe=not bool(args.no_probe),
            discover_repos=bool(args.discover_repos),
            timeout=float(args.timeout),
            dry_run=bool(args.dry_run),
            refresh_snapshot=not bool(args.no_probe),
            workspace_root=Path.cwd(),
        )
        if as_json:
            return _emit_json(res, ok=True)
        node = res["node"]
        print(theme.badge("PASS", f"{res['action'].capitalize()} node '{node['alias']}' ({node['ssh_host']}) role={node['role']}."))
        for step in res.get("next_steps") or []:
            print(f"  next: {step}")
        return 0

    if node_cmd == "list":
        res = list_fleet_nodes(manifest_path=args.manifest)
        if as_json:
            return _emit_json(res, ok=True)
        print(theme.badge("PASS", f"Fleet nodes ({res['node_count']}) at {res['manifest_path']}"))
        for node in res["nodes"]:
            state = "enabled" if node.get("enabled") else "disabled"
            anchor = " [anchor]" if node.get("is_local") or node["alias"] == res["anchor"] else ""
            print(f"  - {node['alias']:<16} {node['ssh_host']:<24} role={node['role']:<8} {state}{anchor}")
        return 0

    if node_cmd == "remove":
        if not args.yes and _can_prompt(args):
            sys.stdout.write(f"Remove node '{args.alias}' from fleet manifest? [y/N]: ")
            sys.stdout.flush()
            ans = (sys.stdin.readline() or "").strip().lower()
            if ans not in {"y", "yes"}:
                return 0
        res = remove_fleet_node(args.alias, manifest_path=args.manifest)
        return _emit_json(res, ok=True) if as_json else (print(theme.badge("PASS", f"Removed node '{res['alias']}'.")) or 0)

    if node_cmd in ("enable", "disable"):
        res = set_fleet_node_enabled(args.alias, node_cmd == "enable", manifest_path=args.manifest)
        if as_json:
            return _emit_json(res, ok=True)
        print(theme.badge("PASS", f"{res['action'].capitalize()} node '{args.alias}'."))
        return 0

    if node_cmd == "refresh":
        res = refresh_fleet_nodes(
            args.alias,
            all_nodes=bool(args.all),
            manifest_path=args.manifest,
            discover_repos=bool(args.discover_repos),
            timeout=float(args.timeout),
        )
        if as_json:
            return _emit_json(res, ok=True)
        print(theme.badge("PASS", f"Refreshed {len(res['refreshed'])} node(s)."))
        return 0

    return 1


def handle_fleet_node_command(sub: str, args: argparse.Namespace) -> int:
    """Dispatch `agyis fleet onboard` and `agyis fleet node <action>`."""
    if sub == "onboard":
        return _handle_onboard(args)
    if sub == "node":
        return _handle_node_command(args)
    return 1


__all__ = [
    "handle_fleet_node_command",
    "interactive_select_candidates",
    "register_node_fleet_subparsers",
]
