# Security policy — beta

LocalHub is an administration panel for a trusted home network. The beta has
automated regression coverage; it has not received an independent security audit.
Do not expose it directly to the public Internet. Prefer a VPN, or a correctly
configured HTTPS reverse proxy with a restricted network path to the application.

## Deployment boundary

- Run as a dedicated unprivileged user. Docker socket access effectively grants
  host administration privileges; enable it deliberately. Console, installers,
  Compose and service password reset are administrator capabilities.
- The default listener is `127.0.0.1:8090`. Configure an explicit interface for
  network access. Set `LOCALHUB_ALLOWED_HOSTS` to a comma-separated list of hostnames
  or IP addresses, without schemes or ports, when using a proxy or custom DNS.
- Terminate TLS at a trusted proxy. Set `LOCALHUB_SECURE_COOKIES=1` for HTTPS-only
  access. Trust forwarded headers only from your proxy; preserve the public Host
  and scheme so same-origin checks work. Never trust arbitrary forwarded IPs.
- First login requires the generated private `INITIAL_PASSWORD.txt`; the setup
  wizard requires a new password of at least 12 characters and rotates sessions.
  Enable 2FA in Settings afterwards. Existing installations retain their login.
- Browser mutations require a session-bound CSRF token. Guest accounts cannot
  administer the host even if an old permission list included administration
  pages. Guest chat, datasets and RAG operate on **shared instance data**: guest
  access is suitable for trusted household members, not tenant isolation.
- Keep the data directory and backups private. LocalHub restricts the instance
  data directory to its owner (`0700`) on POSIX. Permissions are hardened
  for secrets; on Windows configure restrictive NTFS ACLs for the service user.

## Credentials and backups

Service credentials use authenticated Fernet encryption (`passwords.v2.enc`).
Keep `secrets/key.bin` private and back it up together with the ciphertext.
Encryption does not protect against an attacker who can read both files or run
code as the LocalHub user. Invalid ciphertext or missing keys produce an error
without replacing existing files.

The legacy XOR file is read once to create the encrypted file and retained intact
for older-code rollback. Changes made in the beta are not written back to that
legacy copy. Restrict access to it; after accepting the beta and retaining a
private backup, the owner may remove it manually. Never publish either format.

Panel backups contain private application data and may contain API tokens,
service credentials and their key. Ordinary backups exclude the panel login
secret and initial password. Update recovery snapshots include authentication
settings and must remain private. Do not attach data directories or backups to
public issues. Code rollback never automatically overwrites newer user data.

## Updates

Only install releases from a repository you trust. A release is executable code;
SHA-256 checks detect damaged staging/backup files, not a malicious publisher.
Updates have bounded archive extraction, reject links/traversal, and preflight in
isolated data before stopping the running application. The supervisor verifies
startup and restores previous code after a failed or interrupted update.
See [update recovery](docs/BETA.md#updates-and-recovery) for operator recovery.

## Reporting

Do not publish exploit details or secrets in public Issues. Use the repository's
private vulnerability reporting feature if available; otherwise privately contact
the maintainer through their GitHub profile before disclosure. Include version,
affected route, minimal reproduction and impact using test data.
