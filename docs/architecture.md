# How SOGo Files connects to Nextcloud

SOGo loads [the Files frontend](../frontend/files.js) through
`SOGoUIAdditionalJSFiles`. The browser calls `/SOGo/files-api/` on the same
origin. [Nginx](../deploy/nginx-files.conf.example) routes these requests to
the Python bridge over a Unix socket. The bridge checks who is signed in to
SOGo before looking up that mailbox's Nextcloud connection.

## Session validation

The native `0xHIGHFLYxSOGo` cookie is scoped to `/SOGo/`. On each Files API
request the [session adapter](../backend/sogo_session.py) forwards only this
cookie to the fixed `/SOGo/so/` route on `SOGO_INTERNAL_ORIGIN`. It sets the
WebObjects origin headers from `PUBLIC_ORIGIN`, the public HTTPS origin.

The adapter requires a single HTTP 302 redirect to a full mailbox address
under `/SOGo/so/` on that public origin. It reads the mailbox from the
location and never follows the redirect. An anonymous sign-in page cannot
authorize an API call. This depends on native web login with URL username
encryption disabled.

The [packaged probe](../tests/packaged_sogo/README.md) verified these results
on SOGo 5.12.4-1.2 with native SQL login.

- Two mailboxes with the same local part on different domains resolved to
  their distinct full addresses.
- Separate sessions for the same mailbox received distinct cookies.
- A signed-out request returned the login page. After logout the original
  cookie stopped authorizing requests.

SOGo controls session expiry. [Check scheduled cleanup](operations.md#session-expiry)
before deployment. Repeat the probe when upgrading and validate any custom
login flow or URL format against the target installation.

## Nextcloud authorization and storage

1. The user can authorize any account they control on the configured Nextcloud
   server. Login Flow v2 opens Nextcloud's authorization page. The bridge keeps
   the pending token in memory for up to 20 minutes and checks that the same
   SOGo session completes the flow. Run one worker. Restarting cancels pending flows.
2. Nextcloud returns a login name and app password. The bridge retrieves the
   internal user ID through OCS and uses that ID for the WebDAV root. The
   mailbox, login name and internal ID can all differ.
3. The [account store](../backend/store.py) keys one row by the full primary
   mailbox address. It encrypts the credentials and a copy of the owner with
   Fernet, then checks the owner on decryption. Sender identities and additional
   IMAP accounts do not change the lookup.

Established links survive restarts. Follow the [operations guide](operations.md)
when disconnecting accounts, reassigning mailboxes or restoring backups.

## Files and mail delivery

The [bridge](../backend/app.py) uses WebDAV for filename search, file transfers
and folder creation. It uses OCS for sharing. Nextcloud applies the linked account's
permissions. Downloads stream through the bridge.
Attachments use [bounded buffers](operations.md#attachment-capacity).

The browser fetches the original bytes and passes a file to the selected
draft's native file input. SOGo uploads the file and handles mail delivery.
Once sent, the recipient has a separate copy. A public link instead points
to content in Nextcloud, where its owner can revoke access.

When a user chooses **Send by email** in Files, the frontend opens a new
SOGo draft on the primary account and hands off the file or link. The user
reviews and sends the message. **Save to Nextcloud** moves data in the
opposite direction by reading the attachment from SOGo and uploading a copy
through the bridge. Uploads preserve existing files with the same name.

## Upstream references

- [SOGo 5.12.4 root action](https://github.com/Alinto/sogo/blob/SOGo-5.12.4/UI/MainUI/SOGoRootPage.m#L704-L727)
- [SOGo custom JavaScript and content policy](https://www.sogo.nu/files/docs/SOGoInstallationGuide.html)
- [Nextcloud Login Flow v2 and app password revocation](https://docs.nextcloud.com/server/stable/developer_manual/client_apis/LoginFlow/index.html)
- [Nextcloud WebDAV](https://docs.nextcloud.com/server/stable/developer_manual/client_apis/WebDAV/basic.html)
- [Nextcloud OCS Share API](https://docs.nextcloud.com/server/stable/developer_manual/client_apis/OCS/ocs-share-api.html)
