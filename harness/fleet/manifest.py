# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
User-owned Fleet Manifest (`~/.config/agyis/fleet.json`, mode 0600).

Declares physical Ring 3 SSH nodes and optional declarative virtual targets
(`cloud:remote-agent`, `cloud:gemini-api`, `storage:rclone`, `compute:colab-mcp`)
while keeping the distributable harness 100% generic (ADR-014, D7).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from harness.policy.loader import load_policy_safe
from harness.policy.models import AgyisPolicy
from harness.telemetry.config import resolve_machine_id
from harness.utils.state import atomic_write_json, utc_now_iso

MANIFEST_SCHEMA_VERSION = 1
LOCAL_NODE_ALIASES = frozenset({"local", "localhost", "anchor", "coordinator"})
VALID_NODE_ROLES = frozenset({"anchor", "worker", "compute", "handheld", "mobile_companion"})
VALID_VIRTUAL_KINDS = frozenset({"cloud", "storage", "compute"})
_ALIAS_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")
_VIRTUAL_ID_RE = re.compile(r"^[a-z][a-z0-9_-]*:[a-z0-9][a-z0-9_.-]*$")


class FleetManifestError(ValueError):
    """Raised when a fleet manifest cannot be parsed or fails schema validation."""


@dataclass(frozen=True)
class FleetNode:
    """Physical Ring 3 host reachable over OpenSSH ControlMaster (or local anchor)."""

    alias: str
    ssh_host: str
    role: str = "worker"
    hardware_tags: Tuple[str, ...] = ()
    repo_roots: Tuple[str, ...] = ()
    agentapi_port: Optional[int] = None
    ssh_port: Optional[int] = None
    enabled: bool = True
    is_local: bool = False

    def to_dict(self) -> Dict[str, Any]:
        raw = asdict(self)
        raw["hardware_tags"] = list(self.hardware_tags)
        raw["repo_roots"] = list(self.repo_roots)
        return raw


@dataclass(frozen=True)
class VirtualTarget:
    """Declarative Ring 4 / compute / storage offload target (e.g. cloud:remote-agent, compute:colab-mcp)."""

    target_id: str
    kind: str
    surface: str = ""
    capabilities: Tuple[str, ...] = ()
    config: Dict[str, Any] = field(default_factory=dict)
    enabled: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "target_id": self.target_id,
            "kind": self.kind,
            "surface": self.surface,
            "capabilities": list(self.capabilities),
            "config": dict(self.config),
            "enabled": self.enabled,
        }


@dataclass
class FleetManifest:
    """Root user-owned fleet manifest."""

    schema_version: int = MANIFEST_SCHEMA_VERSION
    anchor: str = ""
    nodes: List[FleetNode] = field(default_factory=list)
    virtual_targets: List[VirtualTarget] = field(default_factory=list)
    updated_at: str = field(default_factory=lambda: utc_now_iso(strip_microseconds=True))
    is_synthetic: bool = False

    def get_node(self, alias: str) -> Optional[FleetNode]:
        needle = (alias or "").strip()
        for node in self.nodes:
            if node.alias == needle:
                return node
        if needle.lower() in LOCAL_NODE_ALIASES:
            for node in self.nodes:
                if node.is_local:
                    return node
            if self.anchor:
                for node in self.nodes:
                    if node.alias == self.anchor:
                        return node
            for node in self.nodes:
                if node.role == "anchor":
                    return node
        return None

    def enabled_nodes(self) -> List[FleetNode]:
        return [n for n in self.nodes if n.enabled]

    def get_virtual_target(self, target_id: str) -> Optional[VirtualTarget]:
        needle = (target_id or "").strip()
        for target in self.virtual_targets:
            if target.target_id == needle:
                return target
        return None

    def enabled_virtual_targets(self) -> List[VirtualTarget]:
        return [t for t in self.virtual_targets if t.enabled]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "anchor": self.anchor,
            "updated_at": self.updated_at,
            "nodes": [n.to_dict() for n in self.nodes],
            "virtual_targets": [t.to_dict() for t in self.virtual_targets],
        }


def default_virtual_targets() -> List[VirtualTarget]:
    """Return generic declarative virtual targets (zero personal endpoints or credentials)."""
    return [
        VirtualTarget(
            target_id="cloud:remote-agent",
            kind="cloud",
            surface="4a",
            capabilities=("cloud", "async", "pr_triage", "mobile", "swarm"),
            config={"billing_pool": "shared_account"},
            enabled=True,
        ),
        VirtualTarget(
            target_id="cloud:gemini-api",
            kind="cloud",
            surface="4b",
            capabilities=("cloud", "programmatic", "background", "ci", "airgap"),
            config={"agent": "antigravity-preview-09-2026"},
            enabled=True,
        ),
        VirtualTarget(
            target_id="storage:rclone",
            kind="storage",
            surface="rclone",
            capabilities=("storage", "bulk_sync", "archive", "backup"),
            config={"remote_name": ""},
            enabled=False,
        ),
        VirtualTarget(
            target_id="compute:colab-mcp",
            kind="compute",
            surface="colab-mcp",
            capabilities=("gpu", "cuda", "tpu", "ml", "train", "inference"),
            config={"accelerator": "auto"},
            enabled=False,
        ),
    ]


def resolve_manifest_path(
    manifest_path: Optional[Union[str, Path]] = None,
    *,
    policy: Optional[AgyisPolicy] = None,
    workspace_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Resolve fleet manifest path: explicit arg > AGYIS_FLEET_MANIFEST > policy.fleet.manifest_path."""
    if manifest_path is not None and str(manifest_path).strip():
        return Path(str(manifest_path).strip()).expanduser().resolve()
    env_path = (os.environ.get("AGYIS_FLEET_MANIFEST") or "").strip()
    if env_path:
        return Path(env_path).expanduser().resolve()
    eff_policy = policy if policy is not None else load_policy_safe(workspace_root=workspace_root)
    return Path(eff_policy.fleet.manifest_path).expanduser().resolve()


def _validate_port(value: Any, field_name: str) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 65535:
        raise FleetManifestError(f"{field_name} must be an integer in 1..65535, got {value!r}")
    return value


def _parse_str_tuple(value: Any, field_name: str) -> Tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) for v in value):
        raise FleetManifestError(f"{field_name} must be a list of strings")
    cleaned = [v.strip() for v in value if v.strip()]
    return tuple(dict.fromkeys(cleaned))


def _parse_node_dict(raw: Any, idx: int) -> FleetNode:
    if not isinstance(raw, dict):
        raise FleetManifestError(f"nodes[{idx}] must be a JSON object")
    alias = str(raw.get("alias") or "").strip()
    if not alias or not _ALIAS_RE.match(alias):
        raise FleetManifestError(f"nodes[{idx}].alias is invalid: {alias!r}")
    is_local = bool(raw.get("is_local", False))
    ssh_host = str(raw.get("ssh_host") or "").strip()
    if not ssh_host and not is_local:
        raise FleetManifestError(f"nodes[{idx}] ({alias}): ssh_host is required for non-local nodes")
    role = str(raw.get("role") or "worker").strip().lower()
    if role not in VALID_NODE_ROLES:
        allowed = ", ".join(sorted(VALID_NODE_ROLES))
        raise FleetManifestError(f"nodes[{idx}] ({alias}): role must be one of ({allowed}), got {role!r}")
    return FleetNode(
        alias=alias,
        ssh_host=ssh_host or "localhost",
        role=role,
        hardware_tags=_parse_str_tuple(raw.get("hardware_tags"), f"nodes[{idx}].hardware_tags"),
        repo_roots=_parse_str_tuple(raw.get("repo_roots"), f"nodes[{idx}].repo_roots"),
        agentapi_port=_validate_port(raw.get("agentapi_port"), f"nodes[{idx}].agentapi_port"),
        ssh_port=_validate_port(raw.get("ssh_port"), f"nodes[{idx}].ssh_port"),
        enabled=bool(raw.get("enabled", True)),
        is_local=is_local,
    )


def _parse_virtual_dict(raw: Any, idx: int) -> VirtualTarget:
    if not isinstance(raw, dict):
        raise FleetManifestError(f"virtual_targets[{idx}] must be a JSON object")
    target_id = str(raw.get("target_id") or "").strip()
    if not target_id or not _VIRTUAL_ID_RE.match(target_id):
        raise FleetManifestError(
            f"virtual_targets[{idx}].target_id must match '<kind>:<name>', got {target_id!r}"
        )
    kind = str(raw.get("kind") or target_id.split(":", 1)[0]).strip().lower()
    if kind not in VALID_VIRTUAL_KINDS:
        allowed = ", ".join(sorted(VALID_VIRTUAL_KINDS))
        raise FleetManifestError(f"virtual_targets[{idx}].kind must be one of ({allowed}), got {kind!r}")
    cfg = raw.get("config")
    if cfg is not None and not isinstance(cfg, dict):
        raise FleetManifestError(f"virtual_targets[{idx}].config must be a JSON object")
    return VirtualTarget(
        target_id=target_id,
        kind=kind,
        surface=str(raw.get("surface") or "").strip(),
        capabilities=_parse_str_tuple(raw.get("capabilities"), f"virtual_targets[{idx}].capabilities"),
        config=dict(cfg) if isinstance(cfg, dict) else {},
        enabled=bool(raw.get("enabled", True)),
    )


def manifest_from_dict(data: Any) -> FleetManifest:
    """Validate and construct a FleetManifest from a parsed JSON mapping."""
    if not isinstance(data, dict):
        raise FleetManifestError("Fleet manifest root must be a JSON object")
    ver = data.get("schema_version", MANIFEST_SCHEMA_VERSION)
    if isinstance(ver, bool) or not isinstance(ver, int) or ver != MANIFEST_SCHEMA_VERSION:
        raise FleetManifestError(f"Unsupported fleet manifest schema_version: {ver!r}")

    raw_nodes = data.get("nodes") or []
    if not isinstance(raw_nodes, list):
        raise FleetManifestError("Fleet manifest 'nodes' must be a list")
    nodes: List[FleetNode] = []
    seen_aliases: set[str] = set()
    for idx, item in enumerate(raw_nodes):
        node = _parse_node_dict(item, idx)
        if node.alias in seen_aliases:
            raise FleetManifestError(f"Duplicate node alias in fleet manifest: {node.alias!r}")
        seen_aliases.add(node.alias)
        nodes.append(node)

    raw_virtual = data.get("virtual_targets") or []
    if not isinstance(raw_virtual, list):
        raise FleetManifestError("Fleet manifest 'virtual_targets' must be a list")
    virtual_targets: List[VirtualTarget] = []
    seen_virtual: set[str] = set()
    for idx, item in enumerate(raw_virtual):
        vt = _parse_virtual_dict(item, idx)
        if vt.target_id in seen_virtual:
            raise FleetManifestError(f"Duplicate virtual target_id in fleet manifest: {vt.target_id!r}")
        seen_virtual.add(vt.target_id)
        virtual_targets.append(vt)

    anchor = str(data.get("anchor") or "").strip()
    if not anchor:
        local_node = next((n for n in nodes if n.is_local or n.role == "anchor"), None)
        anchor = local_node.alias if local_node else ""

    return FleetManifest(
        schema_version=ver,
        anchor=anchor,
        nodes=nodes,
        virtual_targets=virtual_targets,
        updated_at=str(data.get("updated_at") or utc_now_iso(strip_microseconds=True)),
    )


def load_manifest(
    manifest_path: Optional[Union[str, Path]] = None,
    *,
    policy: Optional[AgyisPolicy] = None,
    workspace_root: Optional[Union[str, Path]] = None,
    missing_ok: bool = False,
) -> FleetManifest:
    """Read and validate the user-owned fleet manifest."""
    path = resolve_manifest_path(manifest_path, policy=policy, workspace_root=workspace_root)
    if not path.is_file():
        if missing_ok:
            local_alias = resolve_machine_id(workspace_root=workspace_root)
            return FleetManifest(
                anchor=local_alias,
                nodes=[FleetNode(alias=local_alias, ssh_host="localhost", role="anchor", is_local=True)],
                virtual_targets=default_virtual_targets(),
                is_synthetic=True,
            )
        raise FileNotFoundError(
            f"Fleet manifest not found at {path}. Run 'agyis fleet init' to create one."
        )
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise FleetManifestError(f"Failed to read fleet manifest at {path}: {exc}") from exc
    return manifest_from_dict(parsed)


def save_manifest(
    manifest: FleetManifest,
    manifest_path: Optional[Union[str, Path]] = None,
    *,
    policy: Optional[AgyisPolicy] = None,
    workspace_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Atomically persist fleet manifest with strict 0600 file permissions (0700 parent)."""
    path = resolve_manifest_path(manifest_path, policy=policy, workspace_root=workspace_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.parent.chmod(0o700)
    except OSError:
        pass
    manifest.updated_at = utc_now_iso(strip_microseconds=True)
    atomic_write_json(
        path,
        manifest.to_dict(),
        indent=2,
        trailing_newline=True,
        mode=0o600,
        reject_symlink=True,
    )
    os.chmod(path, 0o600)
    return path


def parse_node_spec(spec: str) -> FleetNode:
    """Parse CLI `--node` spec: `alias=ssh_host[:role[:tag1,tag2]]`."""
    raw = (spec or "").strip()
    if "=" not in raw:
        raise FleetManifestError(
            f"Invalid --node spec {spec!r}; expected 'alias=ssh_host[:role[:tag1,tag2]]'."
        )
    alias, rest = raw.split("=", 1)
    alias = alias.strip()
    parts = [p.strip() for p in rest.split(":")]
    ssh_host = parts[0] if parts else ""
    role = parts[1].lower() if len(parts) >= 2 and parts[1] else "worker"
    tags: Tuple[str, ...] = ()
    if len(parts) >= 3 and parts[2]:
        tags = tuple(dict.fromkeys(t.strip() for t in parts[2].split(",") if t.strip()))
    return _parse_node_dict(
        {
            "alias": alias,
            "ssh_host": ssh_host,
            "role": role,
            "hardware_tags": list(tags),
            "enabled": True,
        },
        0,
    )


def init_manifest(
    *,
    manifest_path: Optional[Union[str, Path]] = None,
    anchor_alias: Optional[str] = None,
    anchor_tags: Sequence[str] = (),
    repo_roots: Sequence[str] = (),
    node_specs: Iterable[str] = (),
    include_virtual: bool = True,
    overwrite: bool = False,
    policy: Optional[AgyisPolicy] = None,
    workspace_root: Optional[Union[str, Path]] = None,
) -> Tuple[Path, FleetManifest]:
    """Scaffold and persist a clean generic 0600 fleet manifest."""
    path = resolve_manifest_path(manifest_path, policy=policy, workspace_root=workspace_root)
    if path.exists() and not overwrite:
        raise FileExistsError(
            f"Fleet manifest already exists at {path}. Pass --overwrite to replace."
        )

    eff_anchor = (anchor_alias or "").strip() or resolve_machine_id(workspace_root=workspace_root)
    if not _ALIAS_RE.match(eff_anchor):
        eff_anchor = "anchor-local"

    eff_roots = tuple(dict.fromkeys(str(r).strip() for r in repo_roots if str(r).strip()))
    if not eff_roots and workspace_root is not None:
        eff_roots = (str(Path(workspace_root).resolve()),)

    nodes: List[FleetNode] = [
        FleetNode(
            alias=eff_anchor,
            ssh_host="localhost",
            role="anchor",
            hardware_tags=tuple(dict.fromkeys(t.strip() for t in anchor_tags if t.strip())),
            repo_roots=eff_roots,
            enabled=True,
            is_local=True,
        )
    ]
    seen = {eff_anchor}
    for spec in node_specs:
        node = parse_node_spec(spec)
        if node.alias in seen:
            raise FleetManifestError(f"Duplicate node alias in --node specs: {node.alias!r}")
        seen.add(node.alias)
        nodes.append(node)

    virtuals = default_virtual_targets() if include_virtual else []
    manifest = FleetManifest(
        schema_version=MANIFEST_SCHEMA_VERSION,
        anchor=eff_anchor,
        nodes=nodes,
        virtual_targets=virtuals,
    )
    saved_path = save_manifest(manifest, path)
    return saved_path, manifest


__all__ = [
    "FleetManifest",
    "FleetManifestError",
    "FleetNode",
    "LOCAL_NODE_ALIASES",
    "MANIFEST_SCHEMA_VERSION",
    "VALID_NODE_ROLES",
    "VALID_VIRTUAL_KINDS",
    "VirtualTarget",
    "default_virtual_targets",
    "init_manifest",
    "load_manifest",
    "manifest_from_dict",
    "parse_node_spec",
    "resolve_manifest_path",
    "save_manifest",
]
