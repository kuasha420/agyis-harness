# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Single-source skill deduplication engine across global plugins, standalone user
skills, and workspace `.agents/skills/` + `_agents/skills/` (ADR-030 / v2.2 D3).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
from typing import Any, Dict, List, Optional, Set, Tuple

from harness.utils.context import get_config_dir
from harness.utils.frontmatter import parse_frontmatter
from harness.utils.jsonc import loads_jsonc
from harness.utils.workspace import is_harness_workspace

LEGACY_RENAMED_SKILL_MAP: Dict[str, str] = {
    "psl-audit-toolkit": "agyis-audit-toolkit",
    "psl-harmonize": "agyis-harmonize",
    "psl-stack-backend": "agyis-stack-standards",
    "psl-stack-python": "agyis-stack-standards",
    "psl-stack-shell": "agyis-stack-standards",
    "psl-stack-systems": "agyis-stack-standards",
    "psl-stack-typescript": "agyis-stack-standards",
    "agyis-stack-backend": "agyis-stack-standards",
    "agyis-stack-python": "agyis-stack-standards",
    "agyis-stack-shell": "agyis-stack-standards",
    "agyis-stack-systems": "agyis-stack-standards",
    "agyis-stack-typescript": "agyis-stack-standards",
    "psl-test-cargo": "agyis-test-contracts",
    "psl-test-go": "agyis-test-contracts",
    "psl-test-harmonize": "agyis-test-harmonize",
    "psl-test-node": "agyis-test-contracts",
    "psl-test-python": "agyis-test-contracts",
    "agyis-test-cargo": "agyis-test-contracts",
    "agyis-test-go": "agyis-test-contracts",
    "agyis-test-node": "agyis-test-contracts",
    "agyis-test-python": "agyis-test-contracts",
}


def normalize_skill_name(name: str) -> str:
    """Normalize a skill identifier to lowercase hyphen-separated form."""
    return name.strip().lower().replace("_", "-")


def canonical_skill_key(name: str) -> str:
    """Map a skill identifier (including legacy `psl-*` names) to its canonical key."""
    norm = normalize_skill_name(name)
    return LEGACY_RENAMED_SKILL_MAP.get(norm, norm)


def _is_skill_dir_entry(item: Path) -> bool:
    """Return True if ``item`` is a non-hidden directory containing SKILL.md or any .md file."""
    if item.name.startswith(".") or not item.is_dir():
        return False
    try:
        return (item / "SKILL.md").is_file() or any(item.glob("*.md"))
    except OSError:
        return False


def _read_skill_frontmatter_name(skill_dir: Path) -> Optional[str]:
    """Extract optional YAML frontmatter ``name`` from ``<skill_dir>/SKILL.md``."""
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        return None
    try:
        with skill_md.open("r", encoding="utf-8", errors="replace") as fh:
            head = fh.read(4096)
    except OSError:
        return None
    fm, _ = parse_frontmatter(head)
    raw_name = fm.get("name")
    if isinstance(raw_name, str) and raw_name.strip():
        return raw_name.strip()
    return None


_GENERIC_SKILL_DIR_NAMES: Set[str] = {"skill", "skills", ".", ""}


def _symlink_target_name(item: Path) -> Optional[str]:
    """Return the resolved target basename (or raw link basename if dangling) for a symlink."""
    if not item.is_symlink():
        return None
    try:
        if item.is_dir():
            return item.resolve().name
        return Path(os.readlink(item)).name
    except OSError:
        return None


def _entry_canonical_keys(item: Path) -> Set[str]:
    """Return canonical skill key(s) from dir name, frontmatter ``name:``, and symlink target."""
    keys = {canonical_skill_key(item.name)}
    if item.is_dir():
        fm_name = _read_skill_frontmatter_name(item)
        if fm_name:
            keys.add(canonical_skill_key(fm_name))
        elif item.is_symlink():
            target_name = _symlink_target_name(item)
            if target_name and target_name.strip().lower() not in _GENERIC_SKILL_DIR_NAMES:
                keys.add(canonical_skill_key(target_name))
    elif item.is_symlink():
        target_name = _symlink_target_name(item)
        if target_name and target_name.strip().lower() not in _GENERIC_SKILL_DIR_NAMES:
            keys.add(canonical_skill_key(target_name))
    return {k for k in keys if k}


def _read_disabled_plugins(cfg: Path) -> Set[str]:
    """Return plugin names disabled via ``<cfg>/config.json`` or default-disabled in ``plugin.json``."""
    disabled: Set[str] = set()
    explicitly_enabled: Set[str] = set()
    cfg_file = cfg / "config.json"
    if cfg_file.is_file():
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError, ValueError):
            data = None
        if isinstance(data, dict) and isinstance(data.get("plugins"), dict):
            for name, entry in data["plugins"].items():
                if not isinstance(entry, dict):
                    continue
                pname = str(name).strip()
                if entry.get("enabled") is False:
                    disabled.add(pname)
                elif entry.get("enabled") is True:
                    explicitly_enabled.add(pname)

    plugins_root = cfg / "plugins"
    if plugins_root.is_dir():
        try:
            for pdir in plugins_root.iterdir():
                if not pdir.is_dir() or pdir.name.startswith("."):
                    continue
                if pdir.name in disabled or pdir.name in explicitly_enabled:
                    continue
                pjson = pdir / "plugin.json"
                if not pjson.is_file():
                    continue
                try:
                    pdata = loads_jsonc(pjson.read_text(encoding="utf-8", errors="replace"))
                except (OSError, json.JSONDecodeError, ValueError):
                    continue
                if isinstance(pdata, dict) and pdata.get("disabled") is True:
                    disabled.add(pdir.name)
        except OSError:
            pass
    return disabled


def resolve_workspace_self_plugin_names(ws_root: Path) -> Set[str]:
    """Return plugin names owned by ``ws_root`` itself (self-repo / plugin.json)."""
    names: Set[str] = set()
    if is_harness_workspace(ws_root):
        names.update({"psl-agy-harness", "agyis-harness"})
    plugin_json = ws_root / "plugin.json"
    if plugin_json.is_file():
        try:
            pdata = loads_jsonc(plugin_json.read_text(encoding="utf-8"))
            if isinstance(pdata, dict) and pdata.get("name"):
                names.add(str(pdata["name"]).strip())
        except (OSError, json.JSONDecodeError, ValueError):
            pass
    return names


def _iter_plugin_skill_dirs(plugin_dir: Path) -> List[Path]:
    """Return ordered skill roots for one installed plugin (canonical ``skills/`` before ``harness/skills/``)."""
    roots: List[Path] = []
    for rel in ("skills", Path("harness") / "skills"):
        cand = plugin_dir / rel
        if cand.is_dir():
            roots.append(cand)
    return roots


def _scan_plugin_entries_with_names(
    cfg: Path,
    *,
    plugin_skills_dir: Optional[Path | str] = None,
    exclude_plugins: Optional[Set[str]] = None,
    workspace_root: Optional[Path] = None,
) -> Tuple[Set[str], Dict[str, List[Tuple[str, Path]]]]:
    """Collect raw dir names and canonical-key -> ``(plugin_name, path)`` from active global plugins."""
    raw_names: Set[str] = set()
    by_key: Dict[str, List[Tuple[str, Path]]] = {}
    excluded = exclude_plugins or set()
    disabled = _read_disabled_plugins(cfg)
    resolved_ws = workspace_root.resolve() if workspace_root is not None else None

    if plugin_skills_dir:
        p_dir = Path(plugin_skills_dir).resolve()
        if p_dir.is_dir():
            seen_direct: Set[str] = set()
            for item in sorted(p_dir.iterdir()):
                if not _is_skill_dir_entry(item):
                    continue
                raw_names.add(item.name)
                for key in _entry_canonical_keys(item):
                    if key not in seen_direct:
                        seen_direct.add(key)
                        by_key.setdefault(key, []).append(("", item))

    plugins_root = cfg / "plugins"
    if plugins_root.is_dir():
        for plugin_dir in sorted(plugins_root.iterdir()):
            if not plugin_dir.is_dir() or plugin_dir.name.startswith("."):
                continue
            if plugin_dir.name in disabled or plugin_dir.name in excluded:
                continue
            if resolved_ws is not None:
                try:
                    if plugin_dir.resolve() == resolved_ws:
                        continue
                except OSError:
                    pass
            seen_in_plugin: Set[str] = set()
            for skills_sub in _iter_plugin_skill_dirs(plugin_dir):
                try:
                    children = sorted(skills_sub.iterdir())
                except OSError:
                    continue
                for item in children:
                    if not _is_skill_dir_entry(item):
                        continue
                    raw_names.add(item.name)
                    for key in _entry_canonical_keys(item):
                        if key not in seen_in_plugin:
                            seen_in_plugin.add(key)
                            by_key.setdefault(key, []).append((plugin_dir.name, item))

    return raw_names, by_key


def _scan_plugin_entries(
    cfg: Path,
    *,
    plugin_skills_dir: Optional[Path | str] = None,
    exclude_plugins: Optional[Set[str]] = None,
    workspace_root: Optional[Path] = None,
) -> Tuple[Set[str], Dict[str, List[Path]]]:
    """Collect raw directory names and canonical-key -> paths from active global plugins."""
    raw_names, detailed = _scan_plugin_entries_with_names(
        cfg,
        plugin_skills_dir=plugin_skills_dir,
        exclude_plugins=exclude_plugins,
        workspace_root=workspace_root,
    )
    return raw_names, {key: [p for _, p in entries] for key, entries in detailed.items()}


def _build_realpath_key_map(
    plugin_by_key: Dict[str, List[Path]],
    standalone_by_key: Dict[str, List[Path]],
) -> Dict[str, Set[str]]:
    """Map resolved physical skill directories to their canonical keys for symlink matching."""
    real_map: Dict[str, Set[str]] = {}
    for bucket in (plugin_by_key, standalone_by_key):
        for key, paths in bucket.items():
            for path in paths:
                real_key = os.path.realpath(str(path))
                real_map.setdefault(real_key, set()).add(key)
    return real_map


def _scan_standalone_skills(cfg: Path) -> Dict[str, List[Path]]:
    """Collect canonical-key -> paths for standalone skills under ``<cfg>/skills/``."""
    by_key: Dict[str, List[Path]] = {}
    standalone_dir = cfg / "skills"
    if not standalone_dir.is_dir():
        return by_key
    try:
        children = sorted(standalone_dir.iterdir())
    except OSError:
        return by_key
    for item in children:
        if not _is_skill_dir_entry(item):
            continue
        for key in _entry_canonical_keys(item):
            by_key.setdefault(key, []).append(item)
    return by_key


def get_plugin_provided_skills(
    config_dir: Path | str,
    plugin_skills_dir: Optional[Path | str] = None,
    *,
    exclude_plugins: Optional[Set[str]] = None,
) -> Set[str]:
    """Return directory names of skills already provided by active global plugins."""
    cfg = Path(config_dir).resolve()
    raw_names, _ = _scan_plugin_entries(
        cfg,
        plugin_skills_dir=plugin_skills_dir,
        exclude_plugins=exclude_plugins,
    )
    return raw_names


def get_global_shadowed_skill_keys(
    config_dir: Path | str,
    *,
    plugin_skills_dir: Optional[Path | str] = None,
    exclude_plugins: Optional[Set[str]] = None,
) -> Set[str]:
    """Return canonical normalized skill keys supplied globally by active plugins or config."""
    cfg = Path(config_dir).resolve()
    _, plugin_by_key = _scan_plugin_entries(
        cfg,
        plugin_skills_dir=plugin_skills_dir,
        exclude_plugins=exclude_plugins,
    )
    standalone_by_key = _scan_standalone_skills(cfg)
    return set(plugin_by_key.keys()) | set(standalone_by_key.keys())


def _is_preserved_self_harness_symlink(ws_root: Path, item: Path) -> bool:
    """Return True when ``item`` is a valid in-tree self-harness symlink ``../../harness/skills/<name>``."""
    if not item.is_symlink() or item.parent != (ws_root / ".agents" / "skills"):
        return False
    try:
        target = os.readlink(item)
    except OSError:
        return False
    return target == f"../../harness/skills/{item.name}" and item.is_dir()


def _is_reverse_linked_from_standalone(
    item: Path, standalone_skills_dir: Path, ws_plugin_keys: Set[str], item_keys: Set[str]
) -> bool:
    """Protect a non-symlink workspace skill when standalone ``<cfg>/skills/<name>`` symlinks directly to it."""
    if item.is_symlink() or (item_keys & ws_plugin_keys):
        return False
    if not standalone_skills_dir.is_dir():
        return False
    try:
        resolved_item = item.resolve()
        for cand in standalone_skills_dir.iterdir():
            if cand.is_symlink() and cand.resolve() == resolved_item:
                return True
    except OSError:
        return False
    return False


def _remove_skill_entry(path: Path, *, dry_run: bool) -> bool:
    """Remove a duplicate skill symlink or directory tree unless ``dry_run`` is True."""
    if not (path.exists() or path.is_symlink()):
        return False
    if dry_run:
        return True
    try:
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
        else:
            return False
    except OSError:
        return False
    return True


def _prune_workspace_skills(
    ws_root: Path,
    cfg: Path,
    standalone_skills_dir: Path,
    standalone_by_key: Dict[str, List[Path]],
    *,
    dry_run: bool,
    plugin_skills_dir: Optional[Path | str],
) -> List[str]:
    """Prune workspace duplicate skills against global plugins/config and legacy `_agents/skills/` mirrors."""
    removed: List[str] = []
    self_plugins = resolve_workspace_self_plugin_names(ws_root)
    is_self_harness = is_harness_workspace(ws_root)

    eff_plugin_skills_dir = plugin_skills_dir
    if is_self_harness and eff_plugin_skills_dir is not None:
        try:
            if Path(eff_plugin_skills_dir).resolve().is_relative_to(ws_root):
                eff_plugin_skills_dir = None
        except (ValueError, OSError):
            pass

    _, ws_plugin_by_key = _scan_plugin_entries(
        cfg,
        plugin_skills_dir=eff_plugin_skills_dir,
        exclude_plugins=self_plugins,
        workspace_root=ws_root,
    )
    ws_plugin_keys = set(ws_plugin_by_key.keys())
    global_ws_keys = ws_plugin_keys | set(standalone_by_key.keys())
    global_realpath_to_keys = _build_realpath_key_map(ws_plugin_by_key, standalone_by_key)

    canonical_ws_skills = ws_root / ".agents" / "skills"
    alt_ws_skills = ws_root / "_agents" / "skills"
    removed_set: Set[str] = set()
    surviving_canonical_keys: Set[str] = set()

    if canonical_ws_skills.is_dir():
        for item in sorted(canonical_ws_skills.iterdir()):
            if item.name.startswith(".") or not (item.is_dir() or item.is_symlink()):
                continue
            item_keys = _entry_canonical_keys(item)
            if item.is_symlink() and item.is_dir():
                item_keys |= global_realpath_to_keys.get(os.path.realpath(str(item)), set())
            should_prune = (
                bool(global_ws_keys)
                and not (is_self_harness and _is_preserved_self_harness_symlink(ws_root, item))
                and bool(item_keys & global_ws_keys)
                and not _is_reverse_linked_from_standalone(item, standalone_skills_dir, ws_plugin_keys, item_keys)
            )
            if should_prune and _remove_skill_entry(item, dry_run=dry_run):
                removed.append(str(item))
                removed_set.add(str(item))
            elif _is_skill_dir_entry(item):
                surviving_canonical_keys.update(item_keys)

    if alt_ws_skills.is_dir():
        same_as_canonical = False
        if canonical_ws_skills.is_dir():
            try:
                same_as_canonical = alt_ws_skills.resolve() == canonical_ws_skills.resolve()
            except OSError:
                same_as_canonical = False
        if not same_as_canonical:
            for item in sorted(alt_ws_skills.iterdir()):
                if item.name.startswith(".") or not (item.is_dir() or item.is_symlink()):
                    continue
                item_keys = _entry_canonical_keys(item)
                if item.is_symlink() and item.is_dir():
                    item_keys |= global_realpath_to_keys.get(os.path.realpath(str(item)), set())
                shadows_global = bool(item_keys & global_ws_keys)
                shadows_canonical = bool(item_keys & surviving_canonical_keys)
                if not (shadows_global or shadows_canonical):
                    continue
                if shadows_global and not shadows_canonical and _is_reverse_linked_from_standalone(
                    item, standalone_skills_dir, ws_plugin_keys, item_keys
                ):
                    continue
                if str(item) not in removed_set and _remove_skill_entry(item, dry_run=dry_run):
                    removed.append(str(item))
                    removed_set.add(str(item))

    return removed


def enforce_single_source_skills(
    config_dir: Path | str,
    workspace_dir: Optional[Path | str] = None,
    dry_run: bool = False,
    plugin_skills_dir: Optional[Path | str] = None,
    target: Optional[Path] = None,
    source_dir: Optional[Path] = None,
) -> List[str]:
    """
    Enforce single-source skill delivery (Issue #52 / v2.2 D3).

    1. Prunes standalone duplicate skills in ``<config_dir>/skills/`` shadowed by active plugins.
    2. Prunes redundant workspace duplicate skills (copies, symlinks, dangling symlinks,
       underscore/hyphen aliases, frontmatter-name shadows, legacy ``psl-*`` renames, and
       ``_agents/skills/`` duplicates of ``.agents/skills/``), while preserving repo-local
       custom skills and self-repo in-tree symlinks.
    """
    cfg = Path(config_dir).resolve()
    removed: List[str] = []

    _, all_plugin_by_key = _scan_plugin_entries(cfg, plugin_skills_dir=plugin_skills_dir)
    all_plugin_keys = set(all_plugin_by_key.keys())
    all_plugin_realpaths = _build_realpath_key_map(all_plugin_by_key, {})
    standalone_skills_dir = cfg / "skills"
    standalone_by_key = _scan_standalone_skills(cfg)

    if all_plugin_keys:
        candidate_dirs = [standalone_skills_dir]
        if target is not None and target.parent.name == "plugins":
            candidate_dirs.append(target.parent.parent / "skills")

        seen_dirs: Set[Path] = set()
        for cand_dir in candidate_dirs:
            if not cand_dir.exists() or not cand_dir.is_dir():
                continue
            resolved_cand = cand_dir.resolve()
            if resolved_cand in seen_dirs:
                continue
            seen_dirs.add(resolved_cand)

            if source_dir is not None:
                try:
                    if resolved_cand.is_relative_to(Path(source_dir).resolve()):
                        continue
                except (ValueError, OSError):
                    pass

            for item in sorted(cand_dir.iterdir()):
                if item.name.startswith("."):
                    continue
                if not (item.is_dir() or item.is_symlink()):
                    continue
                item_keys = _entry_canonical_keys(item)
                if item.is_symlink() and item.is_dir():
                    item_keys |= all_plugin_realpaths.get(os.path.realpath(str(item)), set())
                if item_keys & all_plugin_keys:
                    if _remove_skill_entry(item, dry_run=dry_run):
                        removed.append(str(item))

    if workspace_dir is not None:
        ws_root = Path(workspace_dir).resolve()
        removed.extend(
            _prune_workspace_skills(
                ws_root,
                cfg,
                standalone_skills_dir,
                standalone_by_key,
                dry_run=dry_run,
                plugin_skills_dir=plugin_skills_dir,
            )
        )

    return removed


def _resolve_self_plugin_dir_names(cfg: Path, ws: Path, self_plugin_names: Set[str]) -> Set[str]:
    """Return active plugin directory names that belong to ``ws`` (by manifest name or symlink target)."""
    matched = set(self_plugin_names)
    plugins_root = cfg / "plugins"
    if plugins_root.is_dir():
        try:
            for pdir in plugins_root.iterdir():
                if not pdir.is_dir() or pdir.name.startswith("."):
                    continue
                try:
                    if pdir.resolve() == ws:
                        matched.add(pdir.name)
                except OSError:
                    continue
        except OSError:
            pass
    return matched


def _scan_workspace_skills_by_key(
    ws: Path,
    global_keys: Set[str],
    global_realpath_to_keys: Dict[str, Set[str]],
) -> Dict[str, List[Path]]:
    """Collect canonical-key -> paths for workspace `.agents/skills` and `_agents/skills`."""
    ws_by_key: Dict[str, List[Path]] = {}
    seen_ws_dirs: Set[Path] = set()
    for ws_skills_dir in (ws / ".agents" / "skills", ws / "_agents" / "skills"):
        if not ws_skills_dir.is_dir():
            continue
        try:
            resolved_ws_dir = ws_skills_dir.resolve()
        except OSError:
            resolved_ws_dir = ws_skills_dir
        if resolved_ws_dir in seen_ws_dirs:
            continue
        seen_ws_dirs.add(resolved_ws_dir)
        for item in sorted(ws_skills_dir.iterdir()):
            if item.name.startswith("."):
                continue
            if _is_skill_dir_entry(item):
                keys = _entry_canonical_keys(item)
                if item.is_symlink() and item.is_dir():
                    keys |= global_realpath_to_keys.get(os.path.realpath(str(item)), set())
                for key in keys:
                    ws_by_key.setdefault(key, []).append(item)
            elif item.is_symlink() and not item.exists():
                for key in _entry_canonical_keys(item):
                    if key in global_keys:
                        ws_by_key.setdefault(key, []).append(item)
    return ws_by_key


def detect_duplicate_skills(
    workspace_root: Optional[Path | str] = None,
    config_dir: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """
    Audit ``<config_dir>/skills/``, ``<config_dir>/plugins/*/skills/``, and
    ``<workspace>/{.agents,_agents}/skills/`` for duplicate skill registrations
    (exact, normalized `_`/`-`, frontmatter `name:`, symlink-target canonicalization,
    dangling symlink, legacy `psl-*`, and plugin-vs-plugin collisions).
    """
    cfg = get_config_dir(config_dir, respect_plugins_env=True)
    ws = Path(workspace_root).resolve() if workspace_root is not None else Path.cwd().resolve()

    self_plugin_names = _resolve_self_plugin_dir_names(cfg, ws, resolve_workspace_self_plugin_names(ws))
    standalone_by_key = _scan_standalone_skills(cfg)
    _, all_plugin_by_key = _scan_plugin_entries_with_names(cfg)

    other_plugin_by_key: Dict[str, List[Tuple[str, Path]]] = {}
    self_plugin_by_key: Dict[str, List[Tuple[str, Path]]] = {}
    other_plugin_paths_map: Dict[str, List[Path]] = {}
    for key, entries in all_plugin_by_key.items():
        for pname, path in entries:
            if pname in self_plugin_names:
                self_plugin_by_key.setdefault(key, []).append((pname, path))
            else:
                other_plugin_by_key.setdefault(key, []).append((pname, path))
                other_plugin_paths_map.setdefault(key, []).append(path)

    global_keys = set(standalone_by_key.keys()) | set(other_plugin_by_key.keys())
    global_realpath_to_keys = _build_realpath_key_map(other_plugin_paths_map, standalone_by_key)
    ws_by_key = _scan_workspace_skills_by_key(ws, global_keys, global_realpath_to_keys)

    all_keys = sorted(global_keys | set(self_plugin_by_key.keys()) | set(ws_by_key.keys()))
    duplicate_names: List[str] = []
    dups_info: List[Dict[str, Any]] = []
    plugin_collisions: List[str] = []
    self_repo_dual_load_skills: List[str] = []
    self_repo_dual_load_items: List[Dict[str, str]] = []
    seen_dual_ws_paths: Set[str] = set()
    has_prunable = False

    for key in all_keys:
        other_plugins = other_plugin_by_key.get(key, ())
        self_plugins = self_plugin_by_key.get(key, ())
        all_plugins = [*other_plugins, *self_plugins]
        ws_paths = ws_by_key.get(key, ())
        has_any_plugin = bool(all_plugins)

        ws_real_dirs: Set[Path] = set()
        if not has_any_plugin:
            for wp in ws_paths:
                if not wp.is_symlink() and wp.is_dir():
                    try:
                        ws_real_dirs.add(wp.resolve())
                    except OSError:
                        pass

        eff_standalone: List[Path] = []
        for path in standalone_by_key.get(key, ()):
            if not has_any_plugin and path.is_symlink():
                try:
                    if path.resolve() in ws_real_dirs:
                        continue
                except OSError:
                    pass
            eff_standalone.append(path)

        if (
            len(self_plugins) == 1
            and not other_plugins
            and not eff_standalone
            and len(ws_paths) == 1
        ):
            ws_p_str = str(ws_paths[0])
            if ws_p_str not in seen_dual_ws_paths:
                seen_dual_ws_paths.add(ws_p_str)
                self_repo_dual_load_skills.append(key)
                self_repo_dual_load_items.append({
                    "skill": key,
                    "plugin": self_plugins[0][0],
                    "workspace_path": ws_p_str,
                    "plugin_path": str(self_plugins[0][1]),
                })
            continue

        sources: List[Dict[str, str]] = []
        seen_paths: Set[str] = set()
        for path in eff_standalone:
            p_str = str(path)
            if p_str not in seen_paths:
                seen_paths.add(p_str)
                sources.append({"type": "standalone", "path": p_str})

        plugin_entries = all_plugins if (len(all_plugins) > 1 or eff_standalone) else other_plugins
        for pname, path in plugin_entries:
            p_str = str(path)
            if p_str not in seen_paths:
                seen_paths.add(p_str)
                src_entry: Dict[str, str] = {"type": "plugin", "path": p_str}
                if pname:
                    src_entry["plugin"] = pname
                sources.append(src_entry)

        for path in ws_paths:
            p_str = str(path)
            if p_str not in seen_paths:
                seen_paths.add(p_str)
                sources.append({"type": "workspace", "path": p_str})

        if len(sources) > 1:
            duplicate_names.append(key)
            dups_info.append({"skill": key, "sources": sources})
            if all(s["type"] == "plugin" for s in sources):
                plugin_collisions.append(key)
            else:
                has_prunable = True

    if duplicate_names:
        if has_prunable and plugin_collisions:
            remediation = (
                "Prune redundant workspace/standalone skills with 'agyis skills --prune-duplicates' "
                "and disable one conflicting plugin in ~/.gemini/config/config.json to resolve plugin-vs-plugin collisions."
            )
        elif plugin_collisions:
            remediation = (
                "Disable one conflicting plugin in ~/.gemini/config/config.json "
                "(e.g. 'agy plugin disable <plugin>') to resolve plugin-vs-plugin skill collisions."
            )
        else:
            remediation = (
                "Prune redundant workspace skills with 'agyis skills --prune-duplicates' "
                "or run 'python3 -m harness.cli install' to enforce single-source plugin delivery."
            )
        return {
            "status": "WARNING",
            "duplicates": duplicate_names,
            "details": f"Duplicate skill definitions detected across workspace, plugin, or config: {', '.join(duplicate_names)}",
            "duplicate_items": dups_info,
            "self_repo_dual_load_count": len(self_repo_dual_load_skills),
            "self_repo_dual_load_skills": self_repo_dual_load_skills,
            "self_repo_dual_load_items": self_repo_dual_load_items,
            "plugin_collision_count": len(plugin_collisions),
            "plugin_collisions": plugin_collisions,
            "remediation": remediation,
        }

    return {
        "status": "PASS",
        "duplicates": [],
        "details": "No duplicate skill registrations detected across workspace, plugin, or config.",
        "duplicate_items": [],
        "self_repo_dual_load_count": len(self_repo_dual_load_skills),
        "self_repo_dual_load_skills": self_repo_dual_load_skills,
        "self_repo_dual_load_items": self_repo_dual_load_items,
        "plugin_collision_count": 0,
        "plugin_collisions": [],
        "remediation": None,
    }


__all__ = [
    "LEGACY_RENAMED_SKILL_MAP",
    "canonical_skill_key",
    "detect_duplicate_skills",
    "enforce_single_source_skills",
    "get_global_shadowed_skill_keys",
    "get_plugin_provided_skills",
    "normalize_skill_name",
    "resolve_workspace_self_plugin_names",
]
