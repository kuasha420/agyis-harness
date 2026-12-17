<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Storage-Ops Extended Commands & Recovery Reference

Extended recipes supporting `storage-ops`.

## 1. Bounded Disk & Large-File Triage
```bash
df -hT --exclude-type=tmpfs --exclude-type=devtmpfs
du -h -d 1 / 2>/dev/null | sort -hr | head -n 20
du -h -d 1 /var 2>/dev/null | sort -hr | head -n 15
du -h -d 1 /home 2>/dev/null | sort -hr | head -n 15
find / -xdev -type f -size +500M -exec ls -lh {} + 2>/dev/null | sort -k 5 -hr | head -n 20
```

## 2. Arch / Pacman Cache & Orphan Cleanup
```bash
paccache -r        # Keep current + 1 previous version
paccache -ruk0     # Remove uninstalled package tarballs
orphans=$(pacman -Qtdq)
if [ -n "$orphans" ]; then
    sudo pacman -Rns $orphans
else
    echo "No orphan packages found."
fi
```

## 3. Systemd Journal & Docker Reclamation
```bash
journalctl --disk-usage
sudo journalctl --vacuum-size=500M
sudo journalctl --vacuum-time=14d
systemctl status systemd-journald --no-pager

docker system df
docker system prune -f
docker volume ls -qf dangling=true
docker volume prune -f                      # Caution: verify persistent data first
docker system prune -a --volumes -f         # Aggressive full prune
```

## 4. Btrfs, Timeshift & NTFS3 Dirty-Bit Recovery
```bash
btrfs filesystem df / && btrfs filesystem show && btrfs filesystem usage /
sudo btrfs subvolume list -t /
sudo timeshift --list
sudo timeshift --delete --snapshot '<SNAPSHOT_NAME>'
sudo btrfs balance start -dusage=10 -musage=10 /

lsblk -f
blkid | grep -i ntfs || [ $? -eq 1 ]
sudo mount -t ntfs3 -o uid=$(id -u),gid=$(id -g),fmask=0133,dmask=0022,iocharset=utf8 /dev/sdXN /mnt/ntfs
sudo ntfsfix -d /dev/sdXN   # Clear dirty flag if Windows Fast Startup locked RW mount
```
If `ntfsfix -d` fails to unlock RW mounts, boot into Windows and disable Fast Startup or run `chkdsk /f`.
