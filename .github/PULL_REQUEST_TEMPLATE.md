## Summary
<!-- Concise description of the change and which ADR/issue/milestone it addresses -->

## Verification
- [ ] `python3 -m harness.cli test` passes (exit code 0)
- [ ] `agyis audit aff --tests` passes (`100.0/100`)
- [ ] `agyis audit sync-check --include-site` passes
- [ ] `agyis verify --spec` & `agyis verify --anti-synthetic` pass
- [ ] `agyis rules --lint` & `agyis agents validate --json` pass
