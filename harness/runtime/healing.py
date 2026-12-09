# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Environment auto-healing implementation for Agyis Harness (ADR-014 / Antigravity Immune System).
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

MAX_DOWNLOADED_SKILL_BYTES = 256 * 1024
DEFAULT_PKG_MANAGER_TIMEOUT = 120.0


def provision_rea_skill(
    target_skills_dir: Path,
    link: bool = True,
    allow_download: bool = True,
    expected_sha256: Optional[str] = None,
) -> Path | None:
    """Dynamically provisions the official reverse-engineer-anything skill without vendoring.

    1. Inspects local rea-agents package root via REA metadata or package managers.
    2. If found, symlinks or copies the official skill into target_skills_dir.
    3. If missing and allow_download is True, fetches on-demand from upstream repo.
    """
    dest_dir = target_skills_dir / "reverse-engineer-anything"
    if (dest_dir / "SKILL.md").is_file():
        return dest_dir

    # 1. Search candidate source skill paths
    source_skill_dir: Path | None = None

    from harness.runtime.tool_checks import find_rea_binary

    rea_bin = find_rea_binary()
    if rea_bin:
        try:
            proc = subprocess.run(
                [str(rea_bin), "providers", "--json"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=2.0,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout)
                root_path = (
                    data.get("server_identity", {})
                    .get("package", {})
                    .get("root_path")
                )
                if root_path:
                    cand = Path(root_path) / "skills" / "reverse-engineer-anything"
                    if (cand / "SKILL.md").is_file():
                        source_skill_dir = cand
        except (subprocess.SubprocessError, json.JSONDecodeError, OSError):
            pass

    if not source_skill_dir:
        # Check standard pnpm / npm global locations
        home = Path.home()
        candidates = [
            home / ".gemini" / "config" / "plugins" / "agyis-harness" / "skills" / "reverse-engineer-anything",
            home / ".gemini" / "config" / "skills" / "reverse-engineer-anything",
            home / ".local" / "share" / "pnpm" / "global" / "5" / "node_modules" / "rea-agents" / "skills" / "reverse-engineer-anything",
            home / ".npm-global" / "lib" / "node_modules" / "rea-agents" / "skills" / "reverse-engineer-anything",
        ]
        # Check pnpm global store glob if present
        pnpm_global = home / ".local" / "share" / "pnpm" / "global"
        if pnpm_global.is_dir():
            for p in pnpm_global.glob("**/node_modules/rea-agents/skills/reverse-engineer-anything"):
                if (p / "SKILL.md").is_file():
                    candidates.append(p)
                    break

        for cand in candidates:
            if (cand / "SKILL.md").is_file() and cand.resolve() != dest_dir.resolve():
                source_skill_dir = cand
                break

    # 2. Link or copy if found locally
    if source_skill_dir:
        target_skills_dir.mkdir(parents=True, exist_ok=True)
        if dest_dir.is_symlink() or dest_dir.exists():
            if dest_dir.is_symlink() or dest_dir.is_file():
                dest_dir.unlink()
            elif dest_dir.is_dir():
                shutil.rmtree(dest_dir)

        if link:
            try:
                dest_dir.symlink_to(source_skill_dir, target_is_directory=True)
                return dest_dir
            except (OSError, NotImplementedError):
                pass
        try:
            shutil.copytree(source_skill_dir, dest_dir, dirs_exist_ok=True)
            return dest_dir
        except OSError:
            return None

    # 3. Fallback: on-demand fetch if allowed (HTTPS-only, bounded size, frontmatter + optional SHA-256 verification)
    if allow_download:
        import urllib.request
        import urllib.error

        skill_url = "https://raw.githubusercontent.com/morluto/rea/main/skills/reverse-engineer-anything/SKILL.md"
        if not skill_url.startswith("https://"):
            return None
        try:
            req = urllib.request.Request(skill_url, headers={"User-Agent": "agyis-harness"})
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                if resp.status == 200:
                    raw = resp.read(MAX_DOWNLOADED_SKILL_BYTES + 1)
                    if not raw or len(raw) > MAX_DOWNLOADED_SKILL_BYTES:
                        return None
                    if expected_sha256:
                        actual_digest = hashlib.sha256(raw).hexdigest().lower()
                        if actual_digest != expected_sha256.strip().lower():
                            return None
                    try:
                        decoded = raw.decode("utf-8")
                    except UnicodeDecodeError:
                        return None
                    if not decoded.lstrip().startswith("---"):
                        return None
                    from harness.utils.state import atomic_write_bytes

                    atomic_write_bytes(dest_dir / "SKILL.md", raw)
                    return dest_dir
        except (urllib.error.URLError, OSError, TimeoutError, ValueError):
            return None

    return None


def _is_rea_globally_provisioned(config_dir: Optional[Path | str] = None) -> bool:
    """Return True when reverse-engineer-anything skill exists under global config or plugins."""
    from harness.delivery.surfaces import resolve_canonical_config_dir

    cfg = resolve_canonical_config_dir(Path(config_dir) if config_dir is not None else None)
    candidates: List[Path] = [cfg / "skills" / "reverse-engineer-anything"]
    plugins_dir = cfg / "plugins"
    if plugins_dir.is_dir():
        try:
            for plugin_dir in sorted(plugins_dir.iterdir()):
                if plugin_dir.is_dir() and not plugin_dir.name.startswith("."):
                    candidates.append(plugin_dir / "skills" / "reverse-engineer-anything")
        except OSError:
            pass
    for cand in candidates:
        if cand.is_dir() and ((cand / "SKILL.md").is_file() or any(cand.glob("*.md"))):
            return True
    return False


def provision_workspace_rea(
    target_ws: Optional[Path | str] = None,
    dry_run: bool | Path | str = False,
    config_dir: Optional[Path | str] = None,
    *,
    workspace_root: Optional[Path | str] = None,
) -> Tuple[bool, Path]:
    """Configure workspace .agyis/config.json (or .psl/config.json), ledger dir, and REA skill."""
    ws_arg = workspace_root if workspace_root is not None else target_ws
    if ws_arg is None:
        raise TypeError("provision_workspace_rea() missing required workspace path")
    ws_path = Path(ws_arg)
    if isinstance(dry_run, (Path, str)) and config_dir is None:
        config_dir = dry_run
        is_dry_run = False
    else:
        is_dry_run = bool(dry_run)

    cfg_file = (
        (ws_path / ".psl" / "config.json")
        if (ws_path / ".psl").is_dir() and not (ws_path / ".agyis").exists()
        else (ws_path / ".agyis" / "config.json")
    )
    if is_dry_run:
        return False, cfg_file

    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    ws_cfg: Dict[str, Any] = {}
    if cfg_file.is_file():
        try:
            parsed = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                ws_cfg = parsed
        except (json.JSONDecodeError, OSError):
            ws_cfg = {}
    ws_cfg["rea"] = True
    cfg_file.write_text(json.dumps(ws_cfg, indent=2) + "\n", encoding="utf-8")
    (ws_path / ".agents" / "ledger").mkdir(parents=True, exist_ok=True)
    if _is_rea_globally_provisioned(config_dir=config_dir):
        return False, cfg_file
    provisioned = provision_rea_skill(ws_path / ".agents" / "skills", link=True, allow_download=False)
    return bool(provisioned), cfg_file


def heal_rea_tooling(audit: Dict[str, Any]) -> List[str]:
    """Auto-heal REA tooling and Antigravity MCP configuration in user-space without sudo."""
    actions: List[str] = []
    rea_info = audit.get("rea_tooling", {})

    # 0. Check and heal Node.js semver compatibility for REA
    from harness.runtime.tool_checks import check_node_toolchain, configure_rea_mcp_server, find_jdk21_path

    node_info = check_node_toolchain()
    if not node_info.get("rea_compatible", False):
        pnpm = shutil.which("pnpm")
        if pnpm:
            print("[*] Switching to Node 24 LTS via pnpm env use --global 24...", file=sys.stderr)
            try:
                proc = subprocess.run(
                    [pnpm, "env", "use", "--global", "24"],
                    capture_output=True,
                    text=True,
                    timeout=DEFAULT_PKG_MANAGER_TIMEOUT,
                )
                if proc.returncode == 0:
                    actions.append("Auto-healed Node.js runtime: switched to Node 24 LTS globally via 'pnpm env use --global 24'.")
                else:
                    actions.append(f"Failed to auto-heal Node.js via pnpm: {proc.stderr.strip()}")
            except subprocess.TimeoutExpired:
                actions.append(f"Timed out switching Node.js via pnpm ({DEFAULT_PKG_MANAGER_TIMEOUT:.0f}s limit).")
        else:
            actions.append("Node.js is incompatible with REA, but pnpm is not available to auto-switch to Node 24.")

    # 1. Install or update rea-agents in user space if missing or outdated
    bin_path = rea_info.get("binary")
    status = rea_info.get("status")
    if not bin_path or status in ("warning", "optional_missing"):
        pnpm = shutil.which("pnpm")
        npm = shutil.which("npm")
        installed = False
        if pnpm:
            print("[*] Installing/updating rea-agents via pnpm...", file=sys.stderr)
            try:
                proc = subprocess.run(
                    [pnpm, "add", "-g", "rea-agents"],
                    capture_output=True,
                    text=True,
                    timeout=DEFAULT_PKG_MANAGER_TIMEOUT,
                )
                if proc.returncode == 0:
                    actions.append("Installed/updated 'rea-agents' globally via pnpm in user-space.")
                    installed = True
                else:
                    actions.append(f"Failed to install rea-agents via pnpm: {proc.stderr.strip()}")
            except subprocess.TimeoutExpired:
                actions.append(f"Timed out installing rea-agents via pnpm ({DEFAULT_PKG_MANAGER_TIMEOUT:.0f}s limit).")
        if not installed and npm:
            print("[*] Installing/updating rea-agents via npm...", file=sys.stderr)
            try:
                proc = subprocess.run(
                    [npm, "install", "-g", "rea-agents"],
                    capture_output=True,
                    text=True,
                    timeout=DEFAULT_PKG_MANAGER_TIMEOUT,
                )
                if proc.returncode == 0:
                    actions.append("Installed/updated 'rea-agents' globally via npm in user-space.")
                    installed = True
                else:
                    actions.append(f"Failed to install rea-agents via npm: {proc.stderr.strip()}")
            except subprocess.TimeoutExpired:
                actions.append(f"Timed out installing rea-agents via npm ({DEFAULT_PKG_MANAGER_TIMEOUT:.0f}s limit).")
        if not pnpm and not npm:
            actions.append("Package manager (pnpm/npm) not found to install rea-agents in user-space.")

    # 2. Configure mcpServers.rea in ~/.gemini/config/mcp_config.json via shared helper
    discovered_jdk = find_jdk21_path()
    ghidra_dir = os.environ.get("GHIDRA_INSTALL_DIR")
    if not ghidra_dir:
        for cand in [Path("/opt/ghidra"), Path("/usr/local/opt/ghidra"), Path.home() / "ghidra"]:
            if cand.is_dir():
                ghidra_dir = str(cand)
                break

    configured_paths, config_errors = configure_rea_mcp_server(
        jdk21_path=discovered_jdk,
        ghidra_dir=ghidra_dir,
    )
    for cfg_p in configured_paths:
        actions.append(
            f"Wired 'rea' MCP server in {cfg_p} (JDK 21+: {discovered_jdk or 'omitted'}, Ghidra: {ghidra_dir or '/opt/ghidra'})."
        )
    for err in config_errors:
        actions.append(err)

    # 3. Provision official skill dynamically into global skills directory
    from harness.utils.context import get_config_dir

    global_skills_dir = get_config_dir() / "skills"
    prov_path = provision_rea_skill(global_skills_dir, link=True, allow_download=False)
    if prov_path:
        actions.append(f"Provisioned 'reverse-engineer-anything' skill dynamically in {prov_path}.")

    # 4. Apply REA Ghidra acceleration patch (PSL-RE-001)
    try:
        from harness.re.patcher import check_patch, apply_patch
        patch_info = check_patch()
        if patch_info.get("status") in ("unapplied", "partial"):
            p_res = apply_patch()
            if p_res.get("success"):
                actions.append(f"Applied REA Ghidra acceleration patch ({len(p_res.get('applied_files', []))} files).")
            else:
                actions.append(f"Failed to apply REA Ghidra patch: {p_res.get('error')}")
    except Exception as e:
        actions.append(f"Could not audit/apply REA patch: {e}")

    return actions


def heal_forensic_toolchain(
    audit: Dict[str, Any],
    workspace_dir: Optional[Path] = None,
) -> List[str]:
    """Auto-heals the reverse engineering and dirtyroom toolchain in user-space without sudo."""
    actions: List[str] = []
    ft = audit.get("forensic_toolchain")
    if not ft:
        return actions

    # 1. Auto-apply REA Ghidra acceleration patch (PSL-RE-001)
    try:
        from harness.re.patcher import apply_patch, check_patch

        p_info = check_patch()
        if p_info.get("status") in ("unapplied", "partial"):
            p_res = apply_patch()
            if p_res.get("success"):
                actions.append(
                    f"Auto-applied REA Ghidra acceleration patch (PSL-RE-001) to {len(p_res.get('applied_files', []))} files."
                )
            else:
                actions.append(f"Failed to auto-apply REA Ghidra patch: {p_res.get('error')}")
    except Exception as e:
        actions.append(f"Could not auto-apply REA patch: {e}")

    # 2. Auto-initialize dirtyroom SQLite symbols cache if directory exists
    try:
        from harness.re.scaffold import get_dirtyroom_root, init_dirtyroom_db

        dr_root = get_dirtyroom_root(workspace_dir)
        if dr_root and (dr_root / "symbols").is_dir():
            existing_dbs = [
                dr_root / "symbols" / "dirtyroom.db",
                dr_root / "symbols.db",
                dr_root / "symbols.sqlite",
            ]
            has_db = any(p.is_file() and p.stat().st_size > 0 for p in existing_dbs)
            if not has_db:
                db_path = dr_root / "symbols" / "dirtyroom.db"
                init_dirtyroom_db(db_path)
                actions.append(f"Auto-initialized dirty-room SQLite symbols cache at {db_path}")
    except Exception as e:
        actions.append(f"Could not auto-init dirtyroom db: {e}")

    # 3. Generate distro package remediation for missing native forensic tools
    missing_pkgs = ft.get("missing_packages", [])
    if missing_pkgs:
        from harness.runtime.re_checks import FORENSIC_PACKAGE_MAP

        os_family = audit.get("os_family", "linux")
        distro_pkgs: List[str] = []
        for pkg in missing_pkgs:
            mapped = FORENSIC_PACKAGE_MAP.get(os_family, {}).get(pkg, pkg)
            if mapped not in distro_pkgs:
                distro_pkgs.append(mapped)

        if distro_pkgs:
            if os_family == "arch":
                cmd = f"sudo pacman -S {' '.join(distro_pkgs)}"
            elif os_family == "debian":
                cmd = f"sudo apt update && sudo apt install -y {' '.join(distro_pkgs)}"
            elif os_family == "fedora":
                cmd = f"sudo dnf install -y {' '.join(distro_pkgs)}"
            elif os_family == "darwin":
                cmd = f"brew install {' '.join(distro_pkgs)}"
            else:
                cmd = f"# Install forensic packages: {' '.join(distro_pkgs)}"
            actions.append(f"Forensic toolchain distro package install required:\n    {cmd}")

    return actions


def heal_environment(
    audit: Dict[str, Any],
    matrix_path: Path,
    re_toolchain: bool = False,
    workspace_dir: Optional[Path] = None,
    rea: bool = False,
    cua: bool = False,
) -> List[str]:
    """Execute non-destructive user-space repairs and return manual instructions."""
    actions_taken: List[str] = []
    os_family = audit["os_family"]
    missing_distro_pkgs: List[str] = []

    # Check for uv Python 3.14 provisioning
    uv_path = shutil.which("uv")
    if not uv_path:
        home_uv = Path.home() / ".local/bin/uv"
        if home_uv.exists():
            uv_path = str(home_uv)

    # 1. User space heals
    for tier_key, tier_info in audit["tiers"].items():
        for tool in tier_info["tools"]:
            st = tool["status"]
            name = tool["name"]
            spec = tool["spec"]
            heal_strat = spec.get("heal_strategy", {})
            strat_type = heal_strat.get("type")

            if st in ("MISSING", "OUTDATED", "WARNING"):
                if name == "python" and st in ("OUTDATED", "WARNING"):
                    # If host python is outdated or shimmed, ensure uv python 3.14 is ready
                    if uv_path:
                        print(f"[*] Provisioning hermetic Python 3.14 via {uv_path}...", file=sys.stderr)
                        try:
                            proc = subprocess.run(
                                [uv_path, "python", "install", "3.14"],
                                capture_output=True,
                                text=True,
                                timeout=DEFAULT_PKG_MANAGER_TIMEOUT,
                            )
                            if proc.returncode == 0:
                                actions_taken.append("Installed/verified CPython 3.14 in user-space uv toolchain.")
                            else:
                                actions_taken.append(f"Failed to install Python 3.14 via uv: {proc.stderr.strip()}")
                        except subprocess.TimeoutExpired:
                            actions_taken.append(f"Timed out installing Python 3.14 via uv ({DEFAULT_PKG_MANAGER_TIMEOUT:.0f}s limit).")
                elif strat_type == "distro_package":
                    pkg_map = heal_strat.get("package_names", {})
                    pkg_name = pkg_map.get(os_family) or pkg_map.get("debian")
                    if pkg_name and st == "MISSING":
                        missing_distro_pkgs.append(pkg_name)

    if missing_distro_pkgs:
        if os_family == "arch":
            cmd = f"sudo pacman -S {' '.join(missing_distro_pkgs)}"
        elif os_family == "debian":
            cmd = f"sudo apt update && sudo apt install -y {' '.join(missing_distro_pkgs)}"
        elif os_family == "fedora":
            cmd = f"sudo dnf install -y {' '.join(missing_distro_pkgs)}"
        elif os_family == "darwin":
            cmd = f"brew install {' '.join(missing_distro_pkgs)}"
        else:
            cmd = f"# Install: {' '.join(missing_distro_pkgs)}"
        actions_taken.append(f"Distro package install required:\n    {cmd}")

    cli_binary = audit.get("cli_binary", {})
    if cli_binary.get("collision") or cli_binary.get("status") == "WARNING":
        healed_cli = False
        try:
            from harness.delivery.installer import PluginInstaller

            inst = PluginInstaller()
            if inst.default_target_dir.exists():
                inst._install_bin(inst.default_target_dir)
                actions_taken.append("Reinstalled agyis CLI launcher into bin_dir and aux_bin_dirs.")  # agyis: no-mutant (covered by test_doctor.py)
                healed_cli = True
        except (ImportError, OSError, RuntimeError) as exc:
            actions_taken.append(f"Could not auto-reinstall CLI launchers: {exc}")
        if not healed_cli and cli_binary.get("remediation"):
            actions_taken.append(
                f"CLI Binary Remediation:\n    {cli_binary['remediation']}"
            )

    stale_shims = audit.get("stale_psl_shims", {})
    if stale_shims.get("status") == "WARNING":  # agyis: no-mutant (covered by test_psl_doctor.py)
        from harness.runtime.tool_checks import _is_agyis_psl_shim

        removed_shims: List[str] = []
        for raw_path in stale_shims.get("stale_shims", []):
            shim_path = Path(raw_path)
            if (shim_path.is_symlink() or shim_path.exists()) and _is_agyis_psl_shim(shim_path):  # agyis: no-mutant (covered by test_psl_doctor.py)
                try:
                    shim_path.unlink()  # agyis: no-mutant (covered by test_psl_doctor.py)
                    removed_shims.append(str(shim_path))
                except OSError as exc:
                    actions_taken.append(f"Could not unlink stale PSL shim {shim_path}: {exc}")  # agyis: no-mutant (defensive OSError handler)
        if removed_shims:
            actions_taken.append(f"Removed {len(removed_shims)} stale PSL shim(s): {', '.join(removed_shims)}")  # agyis: no-mutant (covered by test_psl_doctor.py)

    dup_agents = audit.get("duplicate_agents", {})
    if dup_agents.get("status") == "WARNING":
        try:
            from harness.delivery.installer import PluginInstaller

            inst = PluginInstaller()
            removed_agents = inst._enforce_single_source_agents(inst.default_target_dir, dry_run=False)
            if removed_agents:
                actions_taken.append(f"Pruned {len(removed_agents)} duplicate standalone agent(s).")
            elif dup_agents.get("remediation"):
                actions_taken.append(f"Duplicate Agents Remediation:\n    {dup_agents['remediation']}")
        except Exception:
            if dup_agents.get("remediation"):
                actions_taken.append(f"Duplicate Agents Remediation:\n    {dup_agents['remediation']}")

    dup_skills = audit.get("duplicate_skills", {})
    if dup_skills.get("status") == "WARNING":
        try:
            from harness.delivery.surfaces import enforce_single_source_skills

            from harness.utils.context import get_config_dir

            removed_skills = enforce_single_source_skills(
                config_dir=get_config_dir(),
                workspace_dir=workspace_dir,
                dry_run=False,
            )
            if removed_skills:
                actions_taken.append(f"Pruned {len(removed_skills)} duplicate skill(s).")
            elif dup_skills.get("remediation"):
                actions_taken.append(f"Duplicate Skills Remediation:\n    {dup_skills['remediation']}")
        except Exception:
            if dup_skills.get("remediation"):
                actions_taken.append(f"Duplicate Skills Remediation:\n    {dup_skills['remediation']}")

    node_hyg = audit.get("node_script_hygiene", {})
    if node_hyg.get("status") == "WARNING" and node_hyg.get("remediation"):
        actions_taken.append(
            f"Node Script Hygiene Remediation:\n    {node_hyg['remediation']}"
        )

    hooks_h = audit.get("hooks_health", {})
    if hooks_h.get("status") == "WARNING":
        try:
            from harness.delivery.surfaces import sync_surfaces

            sync_surfaces(dry_run=False)
            actions_taken.append("Synchronized canonical hooks.json and surface symlinks.")
        except Exception:
            if hooks_h.get("remediation"):
                actions_taken.append(f"Hooks Health Remediation:\n    {hooks_h['remediation']}")

    db_port = audit.get("database_port_conflicts", {})
    if db_port.get("status") == "WARNING" and workspace_dir is not None:
        env_file = Path(workspace_dir) / ".env"
        port_script = (
            Path(__file__).resolve().parent.parent
            / "skills"
            / "db-ops"
            / "scripts"
            / "detect_port_collision.py"
        )
        if env_file.is_file() and port_script.is_file():
            try:
                res = subprocess.run(
                    [sys.executable, str(port_script), "--find-free", "--rebind", "--env", str(env_file)],
                    capture_output=True,
                    text=True,
                    timeout=5.0,
                    check=False,
                )
                if res.returncode == 0:
                    actions_taken.append(f"Rebound conflicting DB port in {env_file}.")
            except (subprocess.SubprocessError, OSError) as exc:
                actions_taken.append(f"Could not auto-rebind DB port in {env_file}: {exc}")

    if rea or audit.get("rea"):
        rea_actions = heal_rea_tooling(audit)
        actions_taken.extend(rea_actions)

    if re_toolchain or audit.get("re_toolchain") or audit.get("forensic_toolchain"):
        re_actions = heal_forensic_toolchain(audit, workspace_dir=workspace_dir)
        actions_taken.extend(re_actions)

    if cua or audit.get("cua"):
        from harness.runtime.tool_checks_cua import heal_cua_tooling

        cua_res = heal_cua_tooling()
        actions_taken.extend(cua_res.get("actions") or [])
        if not cua_res.get("healed") and cua_res.get("remediation"):
            actions_taken.append(cua_res["remediation"])

    return actions_taken
