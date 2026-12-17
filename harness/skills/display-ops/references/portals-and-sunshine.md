<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Display-Ops Portal Fallback & Sunshine Hardening Reference

Extended Wayland portal recovery, Electron PipeWire checks, and Sunshine systemd capability hardening supporting `display-ops`.

## 1. Extended `kscreen-doctor` & Portal `SIGTERM` Fallback
```bash
kscreen-doctor output.1.mode.2560x1440@144 output.1.scale.1.0
kscreen-doctor output.DP-2.enable
kscreen-doctor output.HDMI-A-1.disable
kscreen-doctor output.1.position.0,0 output.2.position.2560,0

# Portal SIGTERM fallback (only if systemctl --user is unresponsive — NEVER SIGKILL / kill -9)
killall -TERM xdg-desktop-portal-kde xdg-desktop-portal 2>/dev/null || [ $? -eq 1 ]
sleep 1
busctl --user introspect org.freedesktop.portal.Desktop /org/freedesktop/portal/desktop >/dev/null 2>&1 || [ $? -eq 1 ]
```

## 2. Electron PipeWire Stream Verification
```bash
<application-binary> --ozone-platform=wayland --enable-features=WebRTCPipeWireCapturer
wpctl status | grep -i portal || [ $? -eq 1 ]
pw-top -b -n 1
```

## 3. Sunshine KMS Capability Hardening & DRM Verification
Granting `cap_sys_admin+ep` on disk gives root-equivalent privileges to anyone who can execute/modify that binary. Prefer systemd ambient capabilities:
```ini
[Service]
AmbientCapabilities=CAP_SYS_ADMIN
CapabilityBoundingSet=CAP_SYS_ADMIN
```
If using `setcap`, restrict ownership/permissions and verify DRM nodes + logs:
```bash
sudo chown root:root $(command -v sunshine) && sudo chmod 0755 $(command -v sunshine)
groups $USER && sudo usermod -aG video,render $USER
ls -la /dev/dri/
journalctl --user -u sunshine -n 50 --no-pager
```
