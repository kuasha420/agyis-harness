#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)
#
# Fail-closed POSIX installer for Agyis Harness (`agyis-harness`).
# Served at: https://kuasha420.github.io/agyis-harness/install.sh

set -eu

DEFAULT_REPO="kuasha420/agyis-harness"
CHANNEL="stable"
VERSION=""
REPO="$DEFAULT_REPO"
ARCHIVE=""
CHECKSUMS=""
NO_SURFACES=0
NO_DOCTOR=0
DRY_RUN=0
ASSUME_YES=0
TMP_DIR=""

usage() {
  cat <<'EOF'
Usage: install.sh [options]

Install Agyis Harness (`agyis`) using uv with fail-closed SHA-256 verification.

Options:
  --channel <stable|rc|dev>  Release channel (default: stable)
  --version <vX.Y.Z[-rcN]>   Pin an exact GitHub release tag
  --repo <owner/repo>        GitHub repository (default: kuasha420/agyis-harness)
  --archive <wheel.whl>      Install from a local wheel (requires --checksums)
  --checksums <SHA256SUMS>   Path to SHA256SUMS.txt for --archive verification
  --no-surfaces              Skip --all-surfaces during `agyis install --global`
  --no-doctor                Skip `agyis doctor` post-install audit
  --dry-run                  Print planned actions without modifying the system
  --yes                      Auto-confirm installing `uv` if missing
  -h, --help                 Show this help message and exit
EOF
}

say() {
  printf '%s\n' "$*"
}

warn() {
  printf 'WARNING: %s\n' "$*" >&2
}

die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

cleanup() {
  if [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ]; then
    rm -rf "$TMP_DIR"
  fi
}

trap cleanup EXIT INT TERM HUP

require_arg() {
  if [ "$#" -lt 2 ] || [ -z "$2" ]; then
    die "Option $1 requires a non-empty argument."
  fi
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --channel)
      require_arg "$@"
      CHANNEL="$2"
      shift 2
      ;;
    --channel=*)
      CHANNEL="${1#*=}"
      shift
      ;;
    --version)
      require_arg "$@"
      VERSION="$2"
      shift 2
      ;;
    --version=*)
      VERSION="${1#*=}"
      shift
      ;;
    --repo)
      require_arg "$@"
      REPO="$2"
      shift 2
      ;;
    --repo=*)
      REPO="${1#*=}"
      shift
      ;;
    --archive)
      require_arg "$@"
      ARCHIVE="$2"
      shift 2
      ;;
    --archive=*)
      ARCHIVE="${1#*=}"
      shift
      ;;
    --checksums)
      require_arg "$@"
      CHECKSUMS="$2"
      shift 2
      ;;
    --checksums=*)
      CHECKSUMS="${1#*=}"
      shift
      ;;
    --no-surfaces)
      NO_SURFACES=1
      shift
      ;;
    --no-doctor)
      NO_DOCTOR=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --yes|-y)
      ASSUME_YES=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "Unknown option: $1 (try --help)"
      ;;
  esac
done

case "$CHANNEL" in
  stable|rc|dev) ;;
  *) die "Invalid --channel '$CHANNEL'. Expected stable, rc, or dev." ;;
esac

case "$REPO" in
  */*)
    case "$REPO" in
      */*/*|/*|*/) die "Invalid --repo '$REPO'. Expected owner/repo." ;;
      *[!A-Za-z0-9._/-]*) die "Invalid characters in --repo '$REPO'." ;;
    esac
    ;;
  *) die "Invalid --repo '$REPO'. Expected owner/repo." ;;
esac

if [ -n "$VERSION" ]; then
  case "$VERSION" in
    *[!A-Za-z0-9._+-]*) die "Invalid characters in --version '$VERSION'." ;;
  esac
fi

if [ -n "$ARCHIVE" ] && [ -z "$CHECKSUMS" ]; then
  die "--archive requires --checksums <SHA256SUMS.txt> for fail-closed verification."
fi
if [ -n "$CHECKSUMS" ] && [ -z "$ARCHIVE" ]; then
  die "--checksums must be used together with --archive."
fi

https_curl() {
  _hc_url="$1"
  _hc_out="$2"
  case "$_hc_url" in
    https://*) ;;
    *) die "Refusing non-HTTPS URL: $_hc_url" ;;
  esac
  curl -fsSL --proto '=https' --tlsv1.2 --connect-timeout 10 --max-time 60 -o "$_hc_out" "$_hc_url"
}

compute_sha256() {
  _cs_file="$1"
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum -- "$_cs_file" | awk '{print tolower($1)}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 -- "$_cs_file" | awk '{print tolower($1)}'
  else
    die "Neither sha256sum nor shasum is available to verify SHA-256 checksums."
  fi
}

verify_sha256() {
  _vs_file="$1"
  _vs_sums="$2"
  _vs_name="$(basename -- "$_vs_file")"

  [ -f "$_vs_file" ] || die "Wheel file not found: $_vs_file"
  [ -f "$_vs_sums" ] || die "Checksums file not found: $_vs_sums"

  _vs_expected="$(awk -v target="$_vs_name" '
    NF >= 2 {
      h = tolower($1)
      f = $2
      sub(/\r$/, "", f)
      sub(/^\*/, "", f)
      n = split(f, parts, "/")
      base = parts[n]
      if (base == target && length(h) == 64 && h ~ /^[0-9a-f]+$/) {
        print h
        exit
      }
    }
  ' "$_vs_sums")"

  if [ -z "$_vs_expected" ]; then
    die "Missing SHA-256 entry for '$_vs_name' in $_vs_sums; refusing unverified install."
  fi

  _vs_actual="$(compute_sha256 "$_vs_file")"
  if [ "$_vs_actual" != "$_vs_expected" ]; then
    die "SHA-256 mismatch for '$_vs_name': expected $_vs_expected, got $_vs_actual."
  fi

  say "Verified SHA-256 for $_vs_name ($_vs_actual)."
}

ensure_local_bin_on_path() {
  _lb_dir="${HOME}/.local/bin"
  case ":${PATH:-}:" in
    *":${_lb_dir}:"*) ;;
    *) PATH="${_lb_dir}:${PATH:-}"; export PATH ;;
  esac
}

resolve_installed_agyis_bin() {
  if [ -n "${UV_TOOL_BIN_DIR:-}" ] && [ -f "${UV_TOOL_BIN_DIR}/agyis" ] && [ -x "${UV_TOOL_BIN_DIR}/agyis" ]; then
    printf '%s\n' "${UV_TOOL_BIN_DIR}/agyis"
    return 0
  fi
  if [ -n "${XDG_BIN_HOME:-}" ] && [ -f "${XDG_BIN_HOME}/agyis" ] && [ -x "${XDG_BIN_HOME}/agyis" ]; then
    printf '%s\n' "${XDG_BIN_HOME}/agyis"
    return 0
  fi
  if [ -n "${HOME:-}" ] && [ -f "${HOME}/.local/bin/agyis" ] && [ -x "${HOME}/.local/bin/agyis" ]; then
    printf '%s\n' "${HOME}/.local/bin/agyis"
    return 0
  fi
  _ri_cmd="$(command -v agyis 2>/dev/null || true)"
  if [ -n "$_ri_cmd" ] && [ -f "$_ri_cmd" ] && [ -x "$_ri_cmd" ]; then
    printf '%s\n' "$_ri_cmd"
    return 0
  fi
  return 1
}

ensure_uv() {
  ensure_local_bin_on_path
  if command -v uv >/dev/null 2>&1; then
    return 0
  fi

  if [ "$DRY_RUN" -eq 1 ]; then
    say "[dry-run] Would bootstrap uv from https://astral.sh/uv/install.sh"
    return 0
  fi

  if [ "$ASSUME_YES" -ne 1 ]; then
    if [ -t 0 ]; then
      printf 'uv is required but not installed. Install uv from https://astral.sh/uv/install.sh? [y/N] '
      read -r _eu_ans || _eu_ans=""
      case "$_eu_ans" in
        y|Y|yes|YES) ;;
        *) die "Aborted: uv is required. Install uv manually and re-run." ;;
      esac
    elif [ -r /dev/tty ] && [ -w /dev/tty ]; then
      printf 'uv is required but not installed. Install uv from https://astral.sh/uv/install.sh? [y/N] ' >/dev/tty
      read -r _eu_ans </dev/tty || _eu_ans=""
      case "$_eu_ans" in
        y|Y|yes|YES) ;;
        *) die "Aborted: uv is required. Install uv manually and re-run." ;;
      esac
    else
      die "uv is required but not installed. Re-run with --yes to bootstrap uv, or install it from https://docs.astral.sh/uv/."
    fi
  fi

  command -v curl >/dev/null 2>&1 || die "curl is required to bootstrap uv."
  _eu_script="${TMP_DIR}/uv-install.sh"
  say "Bootstrapping uv from https://astral.sh/uv/install.sh ..."
  https_curl "https://astral.sh/uv/install.sh" "$_eu_script"
  sh "$_eu_script"
  ensure_local_bin_on_path
  command -v uv >/dev/null 2>&1 || die "uv installation finished, but 'uv' was not found on PATH ($PATH)."
}

resolve_release_assets() {
  _rr_json="$1"
  _rr_py="${TMP_DIR}/parse_release.py"

  cat > "$_rr_py" <<'PY'
import json
import sys

json_path, channel, version = sys.argv[1], sys.argv[2], sys.argv[3]
with open(json_path, "r", encoding="utf-8") as fh:
    data = json.load(fh)

releases = [data] if isinstance(data, dict) else (data if isinstance(data, list) else [])

selected = None
for rel in releases:
    if not isinstance(rel, dict) or rel.get("draft"):
        continue
    tag = str(rel.get("tag_name") or "")
    if version:
        norm_v = version if version.startswith("v") else f"v{version}"
        if tag == version or tag == norm_v:
            selected = rel
            break
    elif channel == "stable":
        if not rel.get("prerelease"):
            selected = rel
            break
    elif channel == "rc":
        selected = rel
        break

if not selected:
    target = version or f"channel={channel}"
    sys.stderr.write(f"ERROR: No matching GitHub release found for {target}.\n")
    sys.exit(1)

wheel_url = ""
wheel_name = ""
sums_url = ""
for asset in selected.get("assets") or []:
    if not isinstance(asset, dict):
        continue
    name = str(asset.get("name") or "")
    url = str(asset.get("browser_download_url") or "")
    if name == "SHA256SUMS.txt" and url:
        sums_url = url
    elif name.endswith(".whl") and url:
        if not wheel_url or name.startswith("agyis_harness-"):
            wheel_url = url
            wheel_name = name

tag_out = str(selected.get("tag_name") or "")
if not wheel_url or not wheel_name:
    sys.stderr.write(f"ERROR: Release {tag_out} is missing a downloadable .whl asset.\n")
    sys.exit(1)
if not sums_url:
    sys.stderr.write(f"ERROR: Release {tag_out} is missing SHA256SUMS.txt; refusing unverified install.\n")
    sys.exit(1)

for field_name, val in (
    ("tag_name", tag_out),
    ("wheel_name", wheel_name),
    ("wheel_url", wheel_url),
    ("sums_url", sums_url),
):
    if any(ch in val for ch in ("\t", "\n", "\r")):
        sys.stderr.write(f"ERROR: Unsafe control character in release metadata field {field_name}.\n")
        sys.exit(1)

print(f"{tag_out}\t{wheel_name}\t{wheel_url}\t{sums_url}")
PY

  if command -v python3 >/dev/null 2>&1 && python3 -c '' >/dev/null 2>&1; then
    python3 "$_rr_py" "$_rr_json" "$CHANNEL" "$VERSION"
  elif command -v uv >/dev/null 2>&1; then
    uv run --no-project --python '>=3.12' python "$_rr_py" "$_rr_json" "$CHANNEL" "$VERSION"
  else
    die "python3 (or uv) is required to parse GitHub release metadata."
  fi
}

OS_NAME="$(uname -s)"
ARCH_NAME="$(uname -m)"
say "Agyis Harness installer — platform: ${OS_NAME} (${ARCH_NAME}), channel: ${CHANNEL}"

case "$OS_NAME" in
  Linux|Darwin) ;;
  *) warn "Untested OS '${OS_NAME}'. Continuing on best-effort basis." ;;
esac

ORIG_PATH="${PATH:-}"
TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/agyis-install.XXXXXX")"

ensure_uv

INSTALL_TARGET=""
if [ -n "$ARCHIVE" ]; then
  say "Mode: local archive with fail-closed SHA-256 verification"
  verify_sha256 "$ARCHIVE" "$CHECKSUMS"
  INSTALL_TARGET="$ARCHIVE"
elif [ "$CHANNEL" = "dev" ] && [ -z "$VERSION" ]; then
  INSTALL_TARGET="git+https://github.com/${REPO}.git@develop"
  if [ "$DRY_RUN" -eq 1 ]; then
    say "[dry-run] Would install from dev branch: ${INSTALL_TARGET}"
  else
    warn "Installing unverified source from ${INSTALL_TARGET} (channel=dev)."
  fi
else
  if [ "$DRY_RUN" -eq 1 ]; then
    if [ -n "$VERSION" ]; then
      say "[dry-run] Would fetch GitHub release '${VERSION}' from ${REPO}, verify SHA256SUMS.txt, and install wheel."
    else
      say "[dry-run] Would fetch latest '${CHANNEL}' release from ${REPO}, verify SHA256SUMS.txt, and install wheel."
    fi
    INSTALL_TARGET="<verified-release-wheel>"
  else
    command -v curl >/dev/null 2>&1 || die "curl is required to download release artifacts."
    if [ -n "$VERSION" ]; then
      case "$VERSION" in
        v*) API_TAG="$VERSION" ;;
        *) API_TAG="v${VERSION}" ;;
      esac
      API_URL="https://api.github.com/repos/${REPO}/releases/tags/${API_TAG}"
    elif [ "$CHANNEL" = "stable" ]; then
      API_URL="https://api.github.com/repos/${REPO}/releases/latest"
    else
      API_URL="https://api.github.com/repos/${REPO}/releases?per_page=20"
    fi

    REL_JSON="${TMP_DIR}/release.json"
    say "Querying GitHub releases: ${API_URL}"
    https_curl "$API_URL" "$REL_JSON"

    ASSET_LINE="$(resolve_release_assets "$REL_JSON")"
    REL_TAG="$(printf '%s' "$ASSET_LINE" | awk -F '\t' '{print $1}')"
    WHEEL_NAME="$(printf '%s' "$ASSET_LINE" | awk -F '\t' '{print $2}')"
    WHEEL_URL="$(printf '%s' "$ASSET_LINE" | awk -F '\t' '{print $3}')"
    SUMS_URL="$(printf '%s' "$ASSET_LINE" | awk -F '\t' '{print $4}')"

    case "$WHEEL_NAME" in
      */*|*\\*|*..*) die "Unsafe wheel filename from release metadata: $WHEEL_NAME" ;;
    esac

    SUMS_FILE="${TMP_DIR}/SHA256SUMS.txt"
    WHEEL_FILE="${TMP_DIR}/${WHEEL_NAME}"

    say "Downloading ${REL_TAG}: SHA256SUMS.txt and ${WHEEL_NAME} ..."
    https_curl "$SUMS_URL" "$SUMS_FILE"
    https_curl "$WHEEL_URL" "$WHEEL_FILE"

    verify_sha256 "$WHEEL_FILE" "$SUMS_FILE"
    INSTALL_TARGET="$WHEEL_FILE"
  fi
fi

INSTALL_CMD="uv tool install --force --python >=3.12 ${INSTALL_TARGET}"
if [ "$NO_SURFACES" -eq 1 ]; then
  PLUGIN_ARGS="install --global"
else
  PLUGIN_ARGS="install --global --all-surfaces"
fi

if [ "$DRY_RUN" -eq 1 ]; then
  say "[dry-run] Would run: ${INSTALL_CMD}"
  say "[dry-run] Would run: agyis ${PLUGIN_ARGS}"
  if [ "$NO_DOCTOR" -eq 0 ]; then
    say "[dry-run] Would run: agyis doctor"
  fi
  say "[dry-run] Done (no changes made)."
  exit 0
fi

say "Installing CLI via uv: ${INSTALL_CMD}"
uv tool install --force --python ">=3.12" "$INSTALL_TARGET"

if command -v uv >/dev/null 2>&1; then
  uv tool update-shell >/dev/null 2>&1 || true
fi

ensure_local_bin_on_path
AGYIS_BIN="$(resolve_installed_agyis_bin || true)"
[ -n "$AGYIS_BIN" ] || die "agyis binary not found after uv tool install."

say "Registering global Antigravity plugin: agyis ${PLUGIN_ARGS}"
if [ "$NO_SURFACES" -eq 1 ]; then
  "$AGYIS_BIN" install --global
else
  "$AGYIS_BIN" install --global --all-surfaces
fi

if [ "$NO_DOCTOR" -eq 0 ]; then
  say "Running health audit: agyis doctor"
  if ! "$AGYIS_BIN" doctor; then
    warn "agyis doctor reported issues above. Review them or run 'agyis doctor --heal'."
  fi
fi

say ""
say "================================================================="
say "  Agyis Harness installed successfully!"
say "================================================================="
say "  Next steps:"
say "    1. Reload Antigravity Desktop (Cmd/Ctrl+Shift+P -> Reload Window)"
say "       so hooks, skills, themes, sidecar, and MCP tools load."
say "    2. Inside any project repository, run:"
say "         agyis onboard ."
say "    3. Check live readiness with:"
say "         agyis status && agyis cockpit status"
case ":${ORIG_PATH}:" in
  *":${HOME}/.local/bin:"*) ;;
  *)
    say ""
    say "  NOTE: Add ~/.local/bin to your shell PATH if 'agyis' is not found:"
    say "    export PATH=\"\$HOME/.local/bin:\$PATH\""
    ;;
esac
say "================================================================="
