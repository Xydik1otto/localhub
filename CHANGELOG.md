# Changes

## 0.3.0-beta.1

- Server-independent defaults, empty service/restart lists and configurable
  Ollama, stacks, disks and credential reset targets.
- Authenticated first-run wizard; existing installations retain configuration.
- Session-bound CSRF, host/origin checks, guest administration restrictions,
  fail-closed guest revocation, atomic authentication saves and audit IP isolation.
- Authenticated credential encryption with non-destructive legacy migration.
- Journaled update staging, code/config snapshots, startup verification,
  automatic failure/interruption recovery and explicit code rollback.
- Ollama capability-based chat model selection and stale history validation.
- Regression tests, cross-platform CI definition and beta/security documentation.
