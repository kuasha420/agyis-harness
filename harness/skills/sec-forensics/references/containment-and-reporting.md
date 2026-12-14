<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Security Forensics Containment, Revocation & PDF Reference

Extended diagnostic recipes supporting `sec-forensics`.

## 1. Ephemeral Read-Only Container Forensics
```bash
docker run --rm -it --network none -v /:/host:ro alpine:latest sh
ls -lchu /host/etc/cron* /host/etc/systemd/system/
sha256sum /host/usr/local/bin/<suspicious_binary>
find /host/usr/bin /host/usr/sbin -type f -mtime -2 -exec ls -lh {} +
ls -la /host/tmp /host/var/tmp /host/dev/shm
```

## 2. Emergency GCP & AWS Credential Revocation
```bash
# GCP IAM Service Account Keys
gcloud iam service-accounts keys list --iam-account=<SERVICE_ACCOUNT_EMAIL>
gcloud iam service-accounts keys delete <KEY_ID> --iam-account=<SERVICE_ACCOUNT_EMAIL> --quiet
gcloud iam service-accounts disable <SERVICE_ACCOUNT_EMAIL>

# AWS IAM Access Keys
aws iam update-access-key --access-key-id <ACCESS_KEY_ID> --status Inactive
aws iam delete-access-key --access-key-id <ACCESS_KEY_ID>
```

## 3. Forensic Incident Report Structure & Headless PDF Compilation
Structure `forensics_report.md` with: **Incident Summary**, **Immediate Containment Actions**, **Evidence Ledger** (SHA-256 hashes, timestamps, IPs), and **Root Cause & Remediation**.

```bash
# Option A: Pandoc + Typst (direct MD -> PDF)
pandoc forensics_report.md -o forensics_report.pdf --pdf-engine=typst

# Intermediate HTML for HTML/CSS renderers
pandoc forensics_report.md -s --toc -o forensics_report.html

# Option B: Weasyprint
python3 -m weasyprint forensics_report.html forensics_report.pdf

# Option C: Headless Chromium
chromium --headless --disable-gpu --run-all-compositor-stages-before-draw \
  --print-to-pdf=forensics_report.pdf forensics_report.html
```
