<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Audio-Ops Extended Commands & Two-Pass Loudnorm Reference

Extended runbook recipes supporting `audio-ops`.

## 1. Extended PipeWire / WirePlumber & IPC Reset
```bash
wpctl status
wpctl inspect <ID>
wpctl set-default <SINK_ID>
wpctl set-volume -l 1.0 <SINK_ID> 5%+
wpctl set-mute <SINK_ID> toggle

# Broken IPC nuclear socket reset (always user systemd, never sudo)
systemctl --user stop pipewire pipewire-pulse wireplumber
rm -f /run/user/$(id -u)/pipewire-0*
systemctl --user start pipewire pipewire-pulse wireplumber
```

## 2. Bluetooth Headset Pairing Sequence
```bash
systemctl status bluetooth --no-pager && rfkill list bluetooth
bluetoothctl power on && bluetoothctl agent on && bluetoothctl default-agent
bluetoothctl scan on
bluetoothctl pair <MAC_ADDRESS>
bluetoothctl trust <MAC_ADDRESS>
bluetoothctl connect <MAC_ADDRESS>
wpctl inspect <BLUETOOTH_NODE_ID>    # Verify A2DP (LDAC/AptX-HD/AAC) vs HFP
```

## 3. Two-Pass Precision EBU R128 Normalization (`ffmpeg`)
```bash
# Pass 1: Measure loudness JSON
ffmpeg -i input.wav -af "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json" -f null - 2>&1 | tail -n 15

# Pass 2: Apply measured linear gain correction
ffmpeg -y -i input.wav \
  -af "loudnorm=I=-16:TP=-1.5:LRA=11:measured_I=-24.12:measured_TP=-6.10:measured_LRA=8.50:measured_thresh=-34.50:offset=0.12:linear=true" \
  -c:a flac output_normalized.flac
```

## 4. VLC & ffmpeg Split-Package Cache Reset
```bash
pacman -Qs vlc && pacman -Qs ffmpeg
sudo pacman -S --needed vlc vlc-plugin-ffmpeg ffmpeg
sudo /usr/lib/vlc/vlc-cache-gen -f /usr/lib/vlc/plugins
rm -rf ~/.config/vlc ~/.cache/vlc
```
