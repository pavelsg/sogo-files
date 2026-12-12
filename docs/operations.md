# Operate SOGo Files

## Session expiry

SOGo controls session expiry and invalidation. Before enabling the bridge,
confirm that a timer or cron job runs native session cleanup according to
your site's idle timeout policy. Verify with a disposable session that the
previously valid cookie no longer authorizes `/SOGo/files-api/status` after
logout and, in a separate test, after idle expiry and cleanup.

In the packaged SOGo 5.12.4-1.2 fixture, a one-minute `SOGoSessionTimeout`
still allowed the idle cookie after 70 seconds. The packaged cron entry ships
commented out. Running `sogo-tool expire-sessions` in the fixture invalidated
the cookie.

## Service restarts

Run one bridge worker. It holds pending Login Flow v2 tokens in memory and
ties each flow to the initiating SOGo session. Users who were authorizing
Nextcloud during a restart must start the flow again. Established connections
survive restarts in MySQL or MariaDB when the bridge retains its credential key.

## Disconnect and mailbox reassignment

The full primary SOGo mailbox address owns the connection. Compose identities
and auxiliary IMAP accounts have no effect on ownership. Reusing an address
can give the next owner access to a predecessor's Nextcloud account.

1. Before deprovisioning, have the user choose **Disconnect** under
   **SOGo Preferences → Nextcloud**. This
   clears the local connection and attempts to revoke the Nextcloud app
   password. If the bridge cannot confirm revocation, follow the prompt
   to revoke the grant in Nextcloud security settings.
2. If Disconnect is unavailable, keep the mailbox inaccessible. Have an
   authorized database operator remove the row in `sogo_files_accounts` whose
   `owner` exactly matches the full SOGo mailbox. Revoke the grant separately
   in Nextcloud.
3. Confirm both the saved connection and the old grant are gone before
   reassigning the address. Review existing public shares separately in
   Nextcloud. Disconnecting leaves those shares in place.

## Backup and recovery

Schedule logical backups of the bridge database with your MySQL or MariaDB
backup tooling. Back up the Fernet `CREDENTIAL_KEY` separately and protect
both backups. A new key cannot decrypt existing connections.

1. Restore the database and dedicated login to an isolated server.
2. Configure the bridge with the recovered key. Verify it can decrypt an
   authorized test connection.
3. Reconcile departed and reassigned mailbox owners before exposing restored
   data. Repeat the [mailbox checks](#disconnect-and-mailbox-reassignment)
   for any deprovisioning that happened after the backup. Revoking a grant
   in Nextcloud also invalidates copies held in backups.

## Attachment capacity

The bridge limits concurrent file buffers based on `ATTACHMENT_MAX_BYTES`.
A larger attachment limit can reduce concurrency. When buffer capacity is busy,
the bridge returns HTTP 503. Retry after active transfers finish. Ordinary
downloads stream separately. If the error persists, check database access
and the credential key because storage failures also return HTTP 503.

## Upgrades

[Verify the release](releases.md) before deployment. When upgrading SOGo,
rerun the [packaged session probe](../tests/packaged_sogo/README.md) against
the target version. The probe uses a specific package version, so check the
fixture matches the target. Repeat the [installation checks](installation.md#6-verify-the-installation)
on a disposable setup before rolling out the upgrade.
