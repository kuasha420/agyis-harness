---
name: storage-ops
description: Workstation and server storage triage, bounded-depth disk checks, pacman/journal/Docker pruning, Btrfs/Timeshift, and ntfs3 mounts.
license: Apache-2.0
compatibility: Antigravity >=2.34, agyis-harness >=2.0
metadata:
  author: "Purrfect Software Limited"
  version: "2.0.0"
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Agyis Storage Operations: Workstation & Disk Triage Runbook

Tool-native runbook for bounded storage triage, Arch/pacman hygiene, journald vacuuming, Docker reclamation, Btrfs/Timeshift snapshots, and kernel `ntfs3` mounts. See [Extended Commands & Recovery](references/commands-and-recovery.md) for full diagnostic blocks.

## Table of Contents
1. [Bounded-Depth Disk Triage](#1-bounded-depth-disk-triage)
2. [Pacman Cache, Journal, and Docker Pruning](#2-pacman-cache-journal-and-docker-pruning)
3. [Btrfs, Timeshift, and Kernel NTFS3 Mounting](#3-btrfs-timeshift-and-kernel-ntfs3-mounting)
4. [Tiered Native UX and Surface Adaptation](#4-tiered-native-ux-and-surface-adaptation)

## 1. Bounded-Depth Disk Triage

Never run unconstrained `du -h /` or unbounded `find /` across virtual filesystems (`/proc`, `/sys`, `/dev`). Always bound depth (`-d 1`) and stay on one filesystem (`-xdev`):
```bash
df -hT --exclude-type=tmpfs --exclude-type=devtmpfs
du -h -d 1 / 2>/dev/null | sort -hr | head -n 20
find / -xdev -type f -size +500M -exec ls -lh {} + 2>/dev/null | sort -k 5 -hr | head -n 20
```

## 2. Pacman Cache, Journal, and Docker Pruning

- **Arch / Pacman Cache**: Retain current + 1 previous version (`paccache -r`), drop uninstalled tarballs (`paccache -ruk0`), and guard orphan removal (`pacman -Qtdq` -> `sudo pacman -Rns` only when non-empty).
- **Systemd Journal**: Audit with `journalctl --disk-usage`, cap via `sudo journalctl --vacuum-size=500M` / `--vacuum-time=14d`, and verify `systemctl status systemd-journald --no-pager`.
- **Docker Reclamation**: Audit with `docker system df`; run `docker system prune -f` for safe cleanup. Inspect `docker volume ls -qf dangling=true` before `docker volume prune -f` or aggressive `docker system prune -a --volumes -f`.

## 3. Btrfs, Timeshift, and Kernel NTFS3 Mounting

- **Btrfs & Timeshift**: Inspect chunks (`btrfs filesystem df /`, `btrfs filesystem usage /`), list subvolumes (`sudo btrfs subvolume list -t /`), prune old snapshots (`sudo timeshift --list`, `sudo timeshift --delete --snapshot '<NAME>'`), and run threshold-bounded balances (`sudo btrfs balance start -dusage=10 -musage=10 /`).
- **In-Kernel `ntfs3` (Linux 5.15+)**: Identify partitions (`lsblk -f`, `blkid | grep -i ntfs || [ $? -eq 1 ]`) and mount directly with `ntfs3` (replacing FUSE `ntfs-3g`):
  ```bash
  sudo mount -t ntfs3 -o uid=$(id -u),gid=$(id -g),fmask=0133,dmask=0022,iocharset=utf8 /dev/sdXN /mnt/ntfs
  ```
  If Windows Fast Startup left a dirty bit blocking RW mounts, clear it with `sudo ntfsfix -d /dev/sdXN` before retrying. See [references/commands-and-recovery.md](references/commands-and-recovery.md).

## 4. Tiered Native UX and Surface Adaptation

Summarize disk usage, reclaimed cache, and mount states via surface-aware `harness.ux` primitives:

| Surface | Primary View | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | Compact host-tokenized `<agent-embed src="file:///.../status_board.html"></agent-embed>` (`<= 450px` height) | Clickable `[mount](file:///...)` + `[Thread (<id>)](conversation://<id>)` pills | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Plain-Unicode reclamation table (`Volume \| Used \| Reclaimed`) | Plain paths & `agy --conversation <id>` hints (no HTML/`conversation://` noise) | `agyis status --widget --surface cli` |
