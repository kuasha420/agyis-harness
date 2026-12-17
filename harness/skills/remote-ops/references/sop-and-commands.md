<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Remote-Ops 5-Phase SOP & Extended Command Reference (ADR-027)

Extended workflow diagrams and operational recipes supporting `remote-ops`.

## 1. 5-Phase Remote Triage Ladder

```mermaid
flowchart TD
    P1["Phase 1: Pre-Flight Probe"] -->|Connectivity Verified| P2["Phase 2: Environment Audit"]
    P2 -->|PATH & Toolchain Verified| P3["Phase 3: Bounded Triage"]
    P3 -->|Defect Isolated| P4["Phase 4: Stdin Script Streaming"]
    P4 -->|Code Verified| P5["Phase 5: Git Reconciliation"]
```

## 2. Extended Phase Recipes
```bash
# Phase 1-2: Reachability, sockets & toolchain audit (auto login-shell promotion)
agyis remote exec <target> "uname -a && uptime"
agyis remote socket status
agyis remote exec <target> "node -v || command -v pm2 || which uv"

# Phase 3: Focused <2KB triage profiles
agyis remote triage <target>
agyis remote triage <target> --profile ports
agyis remote triage <target> --profile services
agyis remote triage <target> --profile resources
agyis remote triage <target> --profile logs --service <service_name> --lines 50

# Phase 4-5: Stdin streaming, staged trap execution & socket cleanup
agyis remote script <target> ./scripts/check_health.py -- arg1 arg2
agyis remote script <target> ./scripts/restart_service.sh
agyis remote script <target> ./scripts/build_step.sh --stage
agyis remote socket cleanup
```
