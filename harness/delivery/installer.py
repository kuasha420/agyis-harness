# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Harness Delivery & Global Plugin Installer (ADR-030).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import shutil
import sys
import tempfile
from typing import Any, Dict, List, Optional
import zipfile

from harness.delivery.bin_launcher import (
    install_launchers,
    is_agyis_launcher_file,
    resolve_bin_config,
    resolve_effective_aux_bin_dirs,
)
from harness.delivery.constants import (
    DEFAULT_SURFACE_NAMES,
    REPO_ROOT,
    SYNC_SURFACE_ITEMS,
    DeliveryMode,
    DeliveryResult,
    get_default_plugin_dir,
    is_packaged_wheel_install,
)
from harness.delivery.copy_install import build_frozen_wheel, copy_distributable_tree
from harness.delivery.surface_merge import verify_target_path_safety
from harness.utils.fs_links import (
    create_platform_link,
    is_link_or_junction,
    resolve_distributable_item,
    unlink_link_or_junction,
)
from harness.delivery.surfaces import (
    enforce_single_source_agents_impl,
    enforce_single_source_skills as enforce_single_source_skills_impl,
    sync_surfaces_impl,
)

_logger = logging.getLogger(__name__)


class PluginInstaller:
    """
    Manages global installation and lifecycle of the agyis-harness plugin.

    Enforces ADR-014 Product vs. Project Bifurcation and strict path safety
    guards to protect the source repository root.
    """

    def __init__(
        self,
        source_dir: Optional[Path] = None,
        default_target_dir: Optional[Path] = None,
        bin_dir: Optional[Path] = None,
        aux_bin_dirs: Optional[List[Path]] = None,
        config_dir: Optional[Path] = None,
        surfaces: Optional[List[Path]] = None,
    ) -> None:
        self.source_dir = Path(source_dir).resolve() if source_dir else REPO_ROOT.resolve()
        if default_target_dir is not None:
            self.default_target_dir = Path(default_target_dir)
        elif "AGYIS_PLUGINS_DIR" in os.environ:
            env_val = os.environ["AGYIS_PLUGINS_DIR"]
            self.default_target_dir = Path(env_val)
        else:
            self.default_target_dir = get_default_plugin_dir()

        from harness.utils.context import get_config_dir

        env_config_dir = os.environ.get("AGYIS_GEMINI_CONFIG_DIR") or os.environ.get("AGYIS_CONFIG_DIR")
        if config_dir is not None or (env_config_dir and env_config_dir.strip()):
            self.config_dir = get_config_dir(config_dir)
            self._config_dir_explicit = True
        elif default_target_dir is not None:
            if self.default_target_dir.parent.name == "plugins":
                self.config_dir = self.default_target_dir.parent.parent.resolve()
            else:
                self.config_dir = (self.default_target_dir.parent / "config").resolve()
            self._config_dir_explicit = False
        else:
            self.config_dir = get_config_dir(respect_plugins_env=True)
            self._config_dir_explicit = False

        env_surfaces = os.environ.get("AGYIS_SURFACES")
        if surfaces is not None:
            self.surfaces = [Path(s).expanduser().resolve() for s in surfaces]
            self._surfaces_explicit = True
        elif env_surfaces and env_surfaces.strip():
            self.surfaces = [
                Path(p).expanduser().resolve()
                for p in env_surfaces.split(os.pathsep)
                if p.strip()
            ]
            self._surfaces_explicit = True
        else:
            base_gemini = self.config_dir.parent
            self.surfaces = [
                (base_gemini / name).resolve()
                for name in DEFAULT_SURFACE_NAMES
            ]
            self._surfaces_explicit = False

        (
            self.bin_dir,
            self._bin_dir_explicit,
            self.aux_bin_dirs,
            self._aux_bin_dirs_explicit,
        ) = resolve_bin_config(bin_dir, aux_bin_dirs)

        # Verify safety guard on default target directory
        self._verify_path_safety(self.default_target_dir, allow_self_target=True)

    def _effective_aux_bin_dirs(self, target: Path) -> List[Path]:
        return resolve_effective_aux_bin_dirs(
            self.aux_bin_dirs,
            target,
            aux_bin_dirs_explicit=self._aux_bin_dirs_explicit,
            bin_dir_explicit=self._bin_dir_explicit,
            default_plugin_dir=get_default_plugin_dir(),
        )

    def _install_bin(self, target: Path) -> Path:
        """Installs standalone CLI executable launcher (agyis) into self.bin_dir and effective auxiliary bin paths."""
        return install_launchers(self.bin_dir, self._effective_aux_bin_dirs(target), self.source_dir, target)

    def _build_frozen_wheel(self, output_dir: Path) -> Path:
        """Builds a binary wheel distribution using uv build (with pip fallback)."""
        return build_frozen_wheel(self.source_dir, output_dir)

    def _cleanup_legacy_plugin(
        self,
        target: Path,
        eff_config: Path,
        dry_run: bool = False,
    ) -> Optional[str]:
        """Removes legacy psl-agy-harness directory & config.json entry when targeting agyis-harness."""
        if target.name != "agyis-harness":
            return None
        if not dry_run:
            self._remove_from_config("psl-agy-harness", config_dir=eff_config)
        legacy_dir = target.parent / "psl-agy-harness"
        if not (legacy_dir.is_symlink() or legacy_dir.exists()):
            return None
        if not dry_run:
            try:
                if legacy_dir.is_symlink() or legacy_dir.is_file():
                    legacy_dir.unlink()
                elif legacy_dir.is_dir():
                    shutil.rmtree(legacy_dir)
            except OSError as exc:
                sys.stderr.write(f"Warning: Failed to remove legacy plugin directory {legacy_dir}: {exc}\n")
        return str(legacy_dir)

    def _verify_path_safety(self, target_dir: Path, *, allow_self_target: bool = False) -> None:
        """Critical safety invariant: target path must NEVER equal or contain source repository root."""
        verify_target_path_safety(self.source_dir, target_dir, allow_self_target=allow_self_target)

    _HARNESS_FALLBACKS: Dict[str, tuple[str, ...]] = {
        "plugin.json": ("harness", "plugin.json"),
        "assets": ("harness", "assets"),
        "themes": ("harness", "themes"),
        "matrix.json": ("harness", "runtime", "matrix.json"),
        "hooks.json": ("harness", "hooks", "hooks.json"),
        "mcp_config.json": ("harness", "gui", "mcp_config.json"),
        "skills": ("harness", "skills"),
        "sidecars": ("harness", "sidecars"),
        "rules": ("harness", "rules"),
    }

    _DISTRIBUTABLE_ORDER: tuple[str, ...] = (
        "plugin.json",
        "assets",
        "themes",
        "harness",
        "matrix.json",
        "hooks.json",
        "mcp_config.json",
        "skills",
        "sidecars",
        "rules",
    )

    _DIR_ITEMS: frozenset[str] = frozenset({"assets", "themes", "harness", "skills", "sidecars", "rules"})

    def _find_distributable_item(self, item_name: str) -> Optional[Path]:
        """Locates canonical source for a distributable item (handling Windows non-symlink Git checkouts)."""
        return resolve_distributable_item(
            self.source_dir,
            item_name,
            self._HARNESS_FALLBACKS.get(item_name),
            expect_dir=item_name in self._DIR_ITEMS,
        )

    def _ensure_source_root_plugin_symlinks(self) -> None:
        """
        Ensures standard top-level plugin symlinks exist at source repository root:
        skills -> harness/skills, rules -> harness/rules,
        hooks.json -> harness/hooks/hooks.json, matrix.json -> harness/runtime/matrix.json.
        Also prunes obsolete top-level `agents` symlink if present.
        """
        if not (self.source_dir / "pyproject.toml").is_file():
            return
        stale_agents = self.source_dir / "agents"
        if stale_agents.is_symlink():
            try:
                stale_agents.unlink()
            except OSError:
                pass
        links = {
            "skills": Path("harness/skills"),
            "rules": Path("harness/rules"),
            "hooks.json": Path("harness/hooks/hooks.json"),
            "matrix.json": Path("harness/runtime/matrix.json"),
            "mcp_config.json": Path("harness/gui/mcp_config.json"),
        }
        for name, rel_target in links.items():
            link_path = self.source_dir / name
            src_target = self.source_dir / rel_target
            if not link_path.exists() and src_target.exists():
                try:
                    link_path.symlink_to(rel_target)
                except OSError:
                    pass

    def _effective_config_dir(self, target: Path) -> Path:
        """Resolves config_dir for a target, isolating custom targets from live ~/.gemini/config."""
        if self._config_dir_explicit:
            return self.config_dir
        resolved_target = target.resolve()
        live_plugins = (Path.home() / ".gemini" / "config" / "plugins").resolve()
        if resolved_target != get_default_plugin_dir().resolve() and resolved_target.parent != live_plugins:
            if resolved_target.parent.name == "plugins":
                return resolved_target.parent.parent.resolve()
            return (resolved_target.parent / "config").resolve()
        return self.config_dir

    def _effective_surfaces(self, eff_config: Path) -> List[Path]:
        """Resolves surfaces for an effective config_dir, avoiding live surfaces for custom targets."""
        if self._surfaces_explicit:
            return self.surfaces
        base_gemini = eff_config.parent
        return [(base_gemini / name).resolve() for name in DEFAULT_SURFACE_NAMES]

    @staticmethod
    def _write_json_atomic(config_path: Path, data: Dict[str, Any]) -> None:
        """Atomically writes JSON config with 0o600 permissions via temp-file + os.replace."""
        from harness.utils.state import atomic_write_json

        atomic_write_json(config_path, data, indent=2, trailing_newline=True, mode=0o600)

    def _update_plugin_config(self, plugin_name: str, config_dir: Optional[Path], *, enable: bool) -> None:
        """Updates plugin enablement entry in config_dir/config.json atomically."""
        if (os.environ.get("AGYIS_SKIP_CONFIG_JSON_WRITE") or "").strip().lower() in ("1", "true", "yes"):
            return
        config_path = (config_dir or self.config_dir) / "config.json"
        if not enable and not config_path.is_file():
            return
        try:
            data = json.loads(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
            if not isinstance(data, dict):
                data = {} if enable else None
            if data is None:
                return
            plugins = data.get("plugins")
            if not isinstance(plugins, dict):
                if not enable:
                    return
                plugins = {}
                data["plugins"] = plugins
            if enable:
                existing = plugins.get(plugin_name)
                entry = dict(existing) if isinstance(existing, dict) else {}
                entry["enabled"] = True
                plugins[plugin_name] = entry
            elif plugin_name in plugins:
                del plugins[plugin_name]
            else:
                return
            self._write_json_atomic(config_path, data)
        except (OSError, json.JSONDecodeError) as exc:
            action = "enable" if enable else "remove"
            _logger.warning("Failed to %s plugin '%s' in %s: %s", action, plugin_name, config_path, exc)

    def _enable_in_config(self, plugin_name: str = "agyis-harness", config_dir: Optional[Path] = None) -> None:
        """Ensures plugin is marked enabled in config_dir/config.json, preserving sibling keys."""
        self._update_plugin_config(plugin_name, config_dir, enable=True)

    def _remove_from_config(self, plugin_name: str = "agyis-harness", config_dir: Optional[Path] = None) -> None:
        """Removes plugin entry from config_dir/config.json atomically if present."""
        self._update_plugin_config(plugin_name, config_dir, enable=False)

    def _enforce_single_source_agents(
        self,
        target: Path,
        dry_run: bool = False,
        config_dir: Optional[Path] = None,
        surfaces: Optional[List[Path]] = None,
    ) -> List[str]:
        """Prunes legacy custom agent files and obsolete surface `agents` symlinks."""
        plugin_agents_dir = self.source_dir / "harness" / "agents"
        if not plugin_agents_dir.is_dir():
            plugin_agents_dir = self.source_dir / "agents"
        return enforce_single_source_agents_impl(
            plugin_agents_dir if plugin_agents_dir.is_dir() else None,
            config_dir or self.config_dir,
            target,
            self.source_dir,
            dry_run=dry_run,
            surfaces=surfaces,
        )

    def _enforce_single_source_skills(
        self,
        target: Path,
        dry_run: bool = False,
        workspace_dir: Optional[Path] = None,
        config_dir: Optional[Path] = None,
    ) -> List[str]:
        """Enforces single-source skill delivery (Issue #52)."""
        plugin_skills_dir = self._find_distributable_item("skills")
        return enforce_single_source_skills_impl(
            config_dir=config_dir or self.config_dir,
            workspace_dir=workspace_dir,
            dry_run=dry_run,
            plugin_skills_dir=plugin_skills_dir,
            target=target,
            source_dir=self.source_dir,
        )

    def sync_surfaces(
        self,
        surfaces: Optional[List[Path]] = None,
        config_dir: Optional[Path] = None,
        dry_run: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Synchronizes all Antigravity surfaces (~/.gemini/antigravity,
        ~/.gemini/antigravity-cli, ~/.gemini/antigravity-ide) to link
        agents, skills, plugins, rules, hooks.json, AGENTS.md to canonical config.
        """
        target_surfaces = (
            [Path(s).resolve() for s in surfaces]
            if surfaces is not None
            else self.surfaces
        )
        cfg_root = Path(config_dir).resolve() if config_dir is not None else self.config_dir
        return sync_surfaces_impl(target_surfaces, cfg_root, dry_run=dry_run)

    def install(
        self,
        mode: Optional[DeliveryMode] = None,
        dry_run: bool = False,
        target_dir: Optional[Path] = None,
        all_surfaces: bool = False,
    ) -> DeliveryResult:
        """
        Installs agyis-harness into the target plugin directory.

        Supports SYMLINK mode (live link in source checkouts) and COPY/WHEEL modes (isolated packaged release).
        """
        if mode is None:
            mode = (
                DeliveryMode.COPY
                if is_packaged_wheel_install(self.source_dir)
                else DeliveryMode.SYMLINK
            )
        target = Path(target_dir) if target_dir is not None else self.default_target_dir
        self._verify_path_safety(target)
        eff_config = self._effective_config_dir(target)
        eff_surfaces = self._effective_surfaces(eff_config)

        # Prune legacy custom agent files and obsolete surface `agents` symlinks
        duplicates_removed = self._enforce_single_source_agents(
            target, dry_run=dry_run, config_dir=eff_config, surfaces=eff_surfaces
        )

        # Enforce single-source skill delivery (Issue #52)
        duplicates_removed.extend(
            self._enforce_single_source_skills(target, dry_run=dry_run, config_dir=eff_config)
        )

        # Multi-surface sync if requested (Issues #29 & #23)
        surfaces_synced: List[Dict[str, Any]] = []
        if all_surfaces:
            surfaces_synced = self.sync_surfaces(
                surfaces=eff_surfaces, config_dir=eff_config, dry_run=dry_run
            )

        # Clean up legacy plugin directory & config entry if migrating to agyis-harness
        legacy_removed = self._cleanup_legacy_plugin(target, eff_config, dry_run=dry_run)
        if legacy_removed:
            duplicates_removed.append(legacy_removed)

        # Distributables discovery
        distributables = [
            item for item in self._DISTRIBUTABLE_ORDER
            if self._find_distributable_item(item) is not None
        ]

        if dry_run:
            items = list(distributables)
            if mode == DeliveryMode.WHEEL:
                items.append("wheel")
            return DeliveryResult(
                success=True,
                mode=mode.value,
                target_dir=target,
                source_dir=self.source_dir,
                items_installed=items,
                duplicates_removed=duplicates_removed,
                surfaces_synced=surfaces_synced,
                message=f"Dry-run: simulate {mode.value} installation to {target}",
            )

        if mode == DeliveryMode.SYMLINK:
            return self._install_symlink_mode(
                target, eff_config, distributables, duplicates_removed, surfaces_synced
            )
        if mode == DeliveryMode.COPY:
            if is_link_or_junction(target):
                unlink_link_or_junction(target)
            target.mkdir(parents=True, exist_ok=True)
            installed_items = copy_distributable_tree(
                self.source_dir, target, self._find_distributable_item
            )
            self._install_bin(target)
            self._enable_in_config(target.name, config_dir=eff_config)
            return DeliveryResult(
                success=True,
                mode=DeliveryMode.COPY.value,
                target_dir=target,
                source_dir=self.source_dir,
                items_installed=installed_items,
                duplicates_removed=duplicates_removed,
                surfaces_synced=surfaces_synced,
                message=f"Successfully packaged and copied plugin to {target}",
            )
        if mode == DeliveryMode.WHEEL:
            return self._install_wheel_mode(
                target, eff_config, duplicates_removed, surfaces_synced
            )

        raise ValueError(f"Unsupported delivery mode: {mode}")

    def _install_symlink_mode(
        self,
        target: Path,
        eff_config: Path,
        distributables: List[str],
        duplicates_removed: List[str],
        surfaces_synced: List[Dict[str, Any]],
    ) -> DeliveryResult:
        """Installs the plugin in SYMLINK mode against a source checkout."""
        if is_packaged_wheel_install(self.source_dir):
            return DeliveryResult(
                success=False,
                mode=DeliveryMode.SYMLINK.value,
                target_dir=target,
                source_dir=self.source_dir,
                items_installed=[],
                duplicates_removed=duplicates_removed,
                surfaces_synced=surfaces_synced,
                message=(
                    "Symlink installation requires an agyis-harness source repository checkout; "
                    "pass --source-dir <checkout-path> (or run from a checkout), "
                    "use --copy when installing from a packaged wheel, or run 'agyis upgrade'."
                ),
            )
        self._ensure_source_root_plugin_symlinks()
        if is_link_or_junction(target):
            try:
                if target.resolve() == self.source_dir.resolve():
                    self._install_bin(target)
                    self._enable_in_config(target.name, config_dir=eff_config)
                    return DeliveryResult(
                        success=True,
                        mode=DeliveryMode.SYMLINK.value,
                        target_dir=target,
                        source_dir=self.source_dir,
                        items_installed=distributables,
                        duplicates_removed=duplicates_removed,
                        surfaces_synced=surfaces_synced,
                        message=f"Symlink already points to source at {target}",
                    )
            except OSError:
                pass
            unlink_link_or_junction(target)
        elif target.exists():
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()

        target.parent.mkdir(parents=True, exist_ok=True)
        link_kind = create_platform_link(target, self.source_dir.resolve())
        self._install_bin(target)
        self._enable_in_config(target.name, config_dir=eff_config)
        link_desc = "symlinked" if link_kind == "symlink" else f"linked ({link_kind})"
        return DeliveryResult(
            success=True,
            mode=DeliveryMode.SYMLINK.value,
            target_dir=target,
            source_dir=self.source_dir,
            items_installed=distributables,
            duplicates_removed=duplicates_removed,
            surfaces_synced=surfaces_synced,
            message=f"Successfully {link_desc} plugin {target} -> {self.source_dir}",
        )

    def _install_wheel_mode(
        self,
        target: Path,
        eff_config: Path,
        duplicates_removed: List[str],
        surfaces_synced: List[Dict[str, Any]],
    ) -> DeliveryResult:
        """Builds and extracts a frozen release wheel into the target plugin directory."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_out = Path(tmp_dir)
            try:
                wheel_path = self._build_frozen_wheel(tmp_out)
            except RuntimeError as exc:
                return DeliveryResult(
                    success=False,
                    mode=DeliveryMode.WHEEL.value,
                    target_dir=target,
                    source_dir=self.source_dir,
                    items_installed=[],
                    duplicates_removed=duplicates_removed,
                    surfaces_synced=surfaces_synced,
                    message=str(exc),
                )
            if is_link_or_junction(target):
                unlink_link_or_junction(target)
            elif target.exists():
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink()
            target.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(wheel_path, "r") as zf:
                zf.extractall(target)
            target_dist = target / "dist"
            target_dist.mkdir(parents=True, exist_ok=True)
            shutil.copy2(wheel_path, target_dist / wheel_path.name)

        installed_items = copy_distributable_tree(
            self.source_dir,
            target,
            self._find_distributable_item,
            skip_harness_package=True,
        )
        installed_items.append("wheel")
        installed_items.append("harness")

        self._install_bin(target)
        self._enable_in_config(target.name, config_dir=eff_config)
        return DeliveryResult(
            success=True,
            mode=DeliveryMode.WHEEL.value,
            target_dir=target,
            source_dir=self.source_dir,
            items_installed=installed_items,
            duplicates_removed=duplicates_removed,
            surfaces_synced=surfaces_synced,
            message=f"Successfully built and installed frozen release wheel to {target}",
        )

    def uninstall(
        self,
        dry_run: bool = False,
        target_dir: Optional[Path] = None,
        clean_surfaces: bool = True,
    ) -> DeliveryResult:
        """
        Uninstalls the plugin from the target directory and unlinks bin_dir / psl.

        Safety invariant: if target is a symlink, unlinks ONLY the symlink
        without touching the resolved source path.
        """
        target = Path(target_dir) if target_dir is not None else self.default_target_dir
        self._verify_path_safety(target, allow_self_target=True)
        eff_config = self._effective_config_dir(target)
        eff_surfaces = self._effective_surfaces(eff_config)

        if not dry_run:
            self._remove_from_config(target.name, config_dir=eff_config)
            eff_aux = self._effective_aux_bin_dirs(target)
            bin_names = ("agyis", "psl", "agyis.cmd", "psl.cmd") if sys.platform == "win32" else ("agyis", "psl")
            targets_to_unlink = [
                d / bname
                for d in [self.bin_dir, *eff_aux]
                for bname in bin_names
            ]
            for target_bin in targets_to_unlink:
                if (target_bin.is_symlink() or target_bin.exists()) and is_agyis_launcher_file(
                    target_bin
                ):
                    try:
                        target_bin.unlink()
                    except (PermissionError, OSError):
                        pass

            self._cleanup_legacy_plugin(target, eff_config, dry_run=False)

        # Clean up surface symlinks / Windows junctions (Issues #29 & #23)
        if clean_surfaces:
            for surface in eff_surfaces:
                if not surface.exists():
                    continue
                for item in tuple(dict.fromkeys((*SYNC_SURFACE_ITEMS, "agents"))):
                    surface_item = surface / item
                    if is_link_or_junction(surface_item):
                        should_unlink = False
                        canon = (eff_config / item).resolve()
                        try:
                            if surface_item.resolve() == canon:
                                should_unlink = True
                        except (OSError, ValueError):
                            pass
                        if not should_unlink and surface_item.is_symlink():
                            try:
                                raw_target = os.readlink(surface_item)
                                raw_resolved = (
                                    (surface / raw_target).resolve()
                                    if not Path(raw_target).is_absolute()
                                    else Path(raw_target).resolve()
                                )
                                if raw_resolved == canon or str(eff_config) in raw_target:
                                    should_unlink = True
                            except OSError:
                                pass
                        if should_unlink and not dry_run:
                            try:
                                unlink_link_or_junction(surface_item)
                            except OSError:
                                pass

        if not target.exists() and not is_link_or_junction(target):
            return DeliveryResult(
                success=True,
                mode="none",
                target_dir=target,
                source_dir=self.source_dir,
                items_installed=[],
                message=f"Target {target} does not exist; nothing to uninstall",
            )

        if is_link_or_junction(target):
            mode = DeliveryMode.SYMLINK.value
        elif (target / "dist").is_dir() or any(target.glob("*.dist-info")):
            mode = DeliveryMode.WHEEL.value
        else:
            mode = DeliveryMode.COPY.value

        if dry_run:
            return DeliveryResult(
                success=True,
                mode=mode,
                target_dir=target,
                source_dir=self.source_dir,
                items_installed=[],
                message=f"Dry-run: simulate removal of {target}",
            )

        if is_link_or_junction(target):
            unlink_link_or_junction(target)
            return DeliveryResult(
                success=True,
                mode=DeliveryMode.SYMLINK.value,
                target_dir=target,
                source_dir=self.source_dir,
                items_installed=[],
                message=f"Successfully unlinked plugin symlink {target}",
            )
        elif target.is_dir():
            target_mode = (
                DeliveryMode.WHEEL.value
                if (target / "dist").is_dir() or any(target.glob("*.dist-info"))
                else DeliveryMode.COPY.value
            )
            shutil.rmtree(target)
            return DeliveryResult(
                success=True,
                mode=target_mode,
                target_dir=target,
                source_dir=self.source_dir,
                items_installed=[],
                message=f"Successfully removed installed plugin directory {target}",
            )
        elif target.is_file():
            target.unlink()
            return DeliveryResult(
                success=True,
                mode="file",
                target_dir=target,
                source_dir=self.source_dir,
                items_installed=[],
                message=f"Successfully removed file {target}",
            )

        return DeliveryResult(
            success=False,
            mode=mode,
            target_dir=target,
            source_dir=self.source_dir,
            items_installed=[],
            message=f"Failed to uninstall unrecognized target type at {target}",
        )

    def is_installed(self, target_dir: Optional[Path] = None) -> bool:
        """Checks whether the plugin is currently installed at target path."""
        target = Path(target_dir) if target_dir is not None else self.default_target_dir
        if not target.exists() and not is_link_or_junction(target):
            return False

        if is_link_or_junction(target):
            try:
                resolved = target.resolve()
                return resolved.exists() and (target / "plugin.json").exists()
            except OSError:
                return False

        if target.is_dir():
            return (target / "plugin.json").exists() and (target / "harness").is_dir()

        return False

    def get_install_info(self, target_dir: Optional[Path] = None) -> Dict[str, Any]:
        """Returns structured metadata about the installed plugin instance."""
        target = Path(target_dir) if target_dir is not None else self.default_target_dir
        installed = self.is_installed(target)

        mode = "none"
        if is_link_or_junction(target):
            mode = "symlink"
        elif target.is_dir() and installed:
            mode = (
                "wheel"
                if (target / "dist").is_dir() or any(target.glob("*.dist-info"))
                else "copy"
            )

        version = None
        plugin_file = target / "plugin.json"
        if plugin_file.is_file():
            try:
                data = json.loads(plugin_file.read_text(encoding="utf-8", errors="replace"))
                if isinstance(data, dict):
                    version = data.get("version")
            except (json.JSONDecodeError, OSError):
                pass

        items: List[str] = []
        if target.exists() and target.is_dir():
            try:
                items = sorted([child.name for child in target.iterdir()])
            except OSError:
                items = []

        return {
            "installed": installed,
            "mode": mode,
            "target_dir": str(target),
            "source_dir": str(self.source_dir),
            "version": version,
            "items": items,
        }


def enforce_single_source_skills(
    config_dir: Path | str,
    workspace_dir: Optional[Path | str] = None,
    dry_run: bool = False,
) -> List[str]:
    """Module-level single-source skill enforcement entrypoint (Issue #52)."""
    return enforce_single_source_skills_impl(
        config_dir=config_dir,
        workspace_dir=workspace_dir,
        dry_run=dry_run,
    )
