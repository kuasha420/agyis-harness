---
name: sec-forensics
description: Ephemeral read-only container triage, emergency GCP/AWS key revocation, stdin remote script streaming, and PDF forensic reports.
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

# PSL Security Forensics: Containment, Cloud Revocation & Triage Runbook

Tool-native runbook for read-only container triage, immediate cloud credential revocation, memory-only remote diagnostics, and headless PDF incident reporting. See [Containment, Revocation & PDF Reference](references/containment-and-reporting.md).

## Table of Contents
1. [Read-Only Container Triage and Credential Revocation](#1-read-only-container-triage-and-credential-revocation)
2. [Remote Script Streaming and PDF Reporting](#2-remote-script-streaming-and-pdf-reporting)
3. [Tiered Native UX and Surface Adaptation](#3-tiered-native-ux-and-surface-adaptation)

## 1. Read-Only Container Triage and Credential Revocation

- **Read-Only Isolated Host Mount**: Never inspect a suspected host via `:rw` mounts or unverified host binaries; isolate with network disabled:
  ```bash
  docker run --rm -v /:/host:ro --network none -it alpine:latest sh
  ```
  Inspect `/host/etc/cron*`, `/host/etc/systemd/system/`, `sha256sum`, and recent `/host/usr/*` modifications without mutating host timestamps.
- **Instant Revocation Precedes Analysis**: Immediately revoke exposed GCP/AWS keys before investigating access logs:
  ```bash
  gcloud iam service-accounts keys delete <KEY_ID> --iam-account=<SERVICE_ACCOUNT_EMAIL> --quiet
  aws iam update-access-key --access-key-id <ACCESS_KEY_ID> --status Inactive
  ```

## 2. Remote Script Streaming and PDF Reporting

- **Zero-Disk Remote Forensics**: Stream diagnostic scripts directly over stdin without copying files to remote disks (`agyis remote script <target> ./triage_probe.py`; use `--stage` only when multi-step staging with automatic trap cleanup is needed, plus `agyis remote triage <target>` for `<2KB` health checks).
- **Forensic PDF Report Compilation**: Document Incident Summary, Containment Actions, Evidence Ledger (SHA-256 hashes, timestamps, IPs), and Remediation in `forensics_report.md`, then compile to PDF via `pandoc forensics_report.md -o forensics_report.pdf --pdf-engine=typst` (or Weasyprint / Headless Chromium in [references/containment-and-reporting.md](references/containment-and-reporting.md)).

## 3. Tiered Native UX and Surface Adaptation

Deliver containment status and forensic report links through surface-aware `harness.ux` primitives:

| Surface | Primary View | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | Compact host-tokenized `<agent-embed src="file:///.../status_board.html"></agent-embed>` (`<= 450px` height) | Clickable `[forensics_report.pdf](file:///.../forensics_report.pdf)` + `[Thread (<id>)](conversation://<id>)` pills | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Plain-Unicode containment table (`Check \| Scope \| Outcome`) | Plain paths & `agy --conversation <id>` hints (no HTML/`conversation://` noise) | `agyis status --widget --surface cli` |
