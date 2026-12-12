# TODO

## Per-user Nextcloud servers

Allow each primary SOGo mailbox to link one Nextcloud account on its own
server. Keep existing installations in fixed-server mode by default.

### Connection and migration

- [ ] Support three administrator-controlled modes. Fixed uses `NEXTCLOUD_URL`,
  allowlist offers approved base URLs, and user-defined accepts public HTTPS
  servers. Reject invalid or ambiguous configuration at startup.
- [ ] In SOGo Preferences, show the permitted choices and the connected server
  and account. Require disconnect and fresh authorization to switch servers.
- [ ] Store the canonical server URL in the encrypted mailbox binding. Migrate
  existing records using the verified original server before changing the
  default. Never infer a missing server from a later configuration. Test
  upgrades, interrupted migrations, backup restores and rollback.
- [ ] Route Login Flow v2, account lookup, WebDAV, search, thumbnails, uploads,
  downloads, attachments, sharing, internal links and revocation through the
  bound server. Recheck policy on use. If a server is removed, block access,
  allow local disconnect and explain how to revoke the grant manually.

### Security release criteria

Keep user-defined servers disabled until all checks below pass. Exercise the
production outbound HTTP client as well as request validation in automated
tests. Record test results and deployment checks before enabling the mode.

- [ ] **URL validation.** Require canonical HTTPS base URLs, including any
  installation subpath. Reject embedded credentials, query strings, fragments,
  ambiguous encodings, path traversal and disallowed ports. Test equivalent
  spellings, lookalike hosts and subpath boundaries. Match approved servers
  exactly on the backend, including when a client bypasses Preferences.
- [ ] **Destination restrictions.** For user-defined URLs, validate every
  resolved IPv4 and IPv6 address and reject non-public destinations, including
  private, loopback, link-local, reserved, unspecified, multicast and cloud
  metadata addresses. Test IP literals, IPv4-mapped IPv6 and mixed DNS answers.
  Keep administrator-approved internal servers isolated from public selection.
- [ ] **DNS rebinding and TLS.** Connect only to validated addresses while
  preserving the original hostname for TLS and certificate verification.
  Apply the policy on retries and new connections. Test changing DNS answers,
  resolution failure, invalid certificates and hostname mismatches. Verify
  blocked destinations receive no connections.
- [ ] **Authorization and redirects.** Bind pending flows to the mailbox,
  initiating SOGo session and selected server. Validate login, polling and
  returned server URLs against that origin, base path and expected routes.
  Reject unexpected redirects. Test server swaps, expired flows, concurrent
  sessions and cross-origin responses, including share and internal links.
- [ ] **Credential isolation.** Test two servers with identical account IDs
  and file paths. Verify each receives only its own app passwords, tokens,
  file data and revocation requests. Keep SOGo cookies confined to SOGo.
  Check errors, logs and browser responses for leaked secrets.
- [ ] **Resource limits.** Bound connection, read and total request time,
  response sizes, concurrent work and request rates per mailbox and destination.
  Test slow, oversized and repeated requests. Confirm one unresponsive server
  cannot block sign-in or file operations for other users.
- [ ] **Network controls.** Document and verify outbound firewall or proxy
  restrictions for the deployment, including IPv6 and metadata services.
  Confirm approved SOGo, database and Nextcloud connections still work.
  Where network enforcement is unavailable, document the residual risk and
  deployment decision.

### End-to-end verification

- [ ] Run two isolated Nextcloud instances, including one hosted under a base
  path. Verify all three modes, independent sessions, server switching and
  revocation. Repeat the existing single-server regression suite.
- [ ] Document configuration, migration, recovery and policy changes. Update
  `.env.example` and container configuration when introducing the settings.
