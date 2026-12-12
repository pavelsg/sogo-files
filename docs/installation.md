# Install SOGo Files with systemd and Nginx

The bridge runs alongside Nginx and listens on a local Unix socket. It needs
network access to a trusted SOGo listener, a dedicated MySQL or MariaDB database
and an HTTPS Nextcloud installation with Login Flow v2.

Before installing, confirm that SOGo uses native web login with full mailbox
addresses and URL username encryption disabled. The session adapter was tested
with SOGo 5.12.4. Check custom authentication or URL formats separately.
[Verify native session cleanup](operations.md#session-expiry) before enabling
the bridge.

## 1. Prepare the database and service accounts

Provision a dedicated database and service login. Restrict the login to the
bridge's source address and grant schema creation and read/write access within
that database. The bridge creates `sogo_files_accounts` on startup.

Create the `sogo-files` system user and `sogo-files-proxy` group, or adapt the
[systemd unit](../deploy/sogo-files.service.example) to your service identities.
Add the Nginx worker user to the proxy group so it can traverse the socket
directory. Restrict membership to the bridge and trusted proxy processes.

## 2. Stage the release

[Verify the release](releases.md) and stage its source root at
`/opt/sogo-files/current`. Make sure the service user can read the application
and execute the virtual environment. Install the pinned dependencies with
CPython 3.12 from the release directory.

```sh
cd /opt/sogo-files/current
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

## 3. Configure the bridge

Create `/etc/sogo-files/service.env` with owner `root:root` and mode `0600`.
The release archive excludes environment files, including `.env.example`.
Use this template and replace the example hosts and credentials.

```dotenv
NEXTCLOUD_URL=https://cloud.example.com
PUBLIC_ORIGIN=https://mail.example.com
SOGO_INTERNAL_ORIGIN=http://127.0.0.1:20000
MYSQL_DSN="mysql://sogo_files:REPLACE_WITH_DATABASE_PASSWORD@db.example.com:3306/sogo_files?tls=verify-identity"
CREDENTIAL_KEY=REPLACE_WITH_GENERATED_FERNET_KEY
ATTACHMENT_MAX_BYTES=15728640
UPLOAD_MAX_BYTES=104857600
ATTACHMENT_DEBUG_NOTICE=0
```

- **`NEXTCLOUD_URL`** is the canonical HTTPS base URL, including any base path.
- **`PUBLIC_ORIGIN`** is the browser-facing SOGo HTTPS origin without a path.
- **`SOGO_INTERNAL_ORIGIN`** identifies the listener trusted with SOGo session
  cookies. Its default is `http://127.0.0.1:20000`. A port and trailing slash
  are optional. The bridge appends `/SOGo/so/`. HTTP requires a literal
  loopback IP such as `127.0.0.1` or `[::1]`. For a separate host use HTTPS,
  for example `https://sogo.example.com:8443`, with a certificate valid for
  that host and trusted by HTTPX.
- **`MYSQL_DSN`** requires a `mysql://` URI, an explicit port and a
  percent-encoded password (16–256 characters before encoding). Use
  `?tls=verify-identity` for server verification. Append
  `&ca=/absolute/path.pem` for a private CA readable by the service.
  Use `?tls=disabled` only on an explicitly trusted local or private transport.
- **`ATTACHMENT_MAX_BYTES`** defaults to 15 MiB and accepts 1 through
  104857600 bytes. Allow room for MIME encoding, other attachments and the
  message body under both SOGo and SMTP message limits.
- **`UPLOAD_MAX_BYTES`** limits each file uploaded to Nextcloud, including
  received attachments saved from SOGo. It accepts 1 through 104857600 bytes
  and defaults to 100 MiB. Nextcloud still enforces quota and file policies.
- **`ATTACHMENT_DEBUG_NOTICE`** defaults to `0`. Set it to `1` and restart
  the bridge to show the per-file limit in the picker and a temporary notice
  when Files hands an attachment to SOGo. The limit always applies.
- **`CREDENTIAL_KEY`** protects saved Nextcloud credentials. Generate it once
  for a new installation using the release's virtual environment. Preserve the
  same key across upgrades and [back it up separately](operations.md#backup-and-recovery).

```sh
/opt/sogo-files/current/.venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

## 4. Start the bridge and configure Nginx

Run these commands with administrative privileges from the release directory.

```sh
install -m 0644 deploy/sogo-files.service.example /etc/systemd/system/sogo-files.service
systemctl daemon-reload
systemctl enable --now sogo-files.service
systemctl status sogo-files.service
```

Keep one worker on `/run/sogo-files/api.sock`. Pending Nextcloud logins
[depend on that worker](operations.md#service-restarts).

Include both [Nginx locations](../deploy/nginx-files.conf.example) in the server
block handling `PUBLIC_ORIGIN`. They forward the SOGo cookie and strip the
`/SOGo/files-api/` prefix. When upgrading an existing deployment with only
the general API location, add the exact `/SOGo/files-api/upload` location.
It allows 100 MiB uploads while other API requests retain a 16 KiB limit.
Run `nginx -t` before reloading Nginx. If you
changed the worker user's group membership, restart Nginx.

## 5. Install the SOGo frontend

Run [the installer](../deploy/install-frontend.sh) with permission to write
SOGo's resource directory. It defaults to
`/usr/share/GNUstep/SOGo/WebServerResources`. Pass a different resource
directory as its first argument if needed.

```sh
./deploy/install-frontend.sh
```

Merge the [additional script setting](../deploy/sogo.conf.example) into the
existing SOGo configuration and restart SOGo. Serve `files.css` alongside
`files.js`. If you version the asset path for caching, update the script path
in SOGo to match.

## 6. Verify the installation

Use disposable accounts, sample files and a test recipient on a setup with
mail delivery enabled.

1. Request `/SOGo/files-api/status` on the public SOGo origin without cookies.
   Expect HTTP 401.
2. Sign in to two SOGo mailboxes in separate browser sessions. Open
   **Preferences → Nextcloud** from the sidebar and directly from the
   attachment picker's settings. Link each mailbox to an independently named
   Nextcloud account. Return to the draft and refresh the picker. Confirm
   each mailbox sees only its own connection.
3. Browse folders, navigate via breadcrumbs and compare a downloaded file
   byte for byte with the original. Create a sharing link in Files and revoke
   it in Nextcloud.
4. Create a folder and upload a file larger than 16 KiB within the configured
   limit. Repeat with the same filename and verify the original is preserved.
5. Test **Open in Nextcloud** with a file and a folder. Confirm each opens
   in another tab using the browser's Nextcloud session, leaves the current
   folder or draft in place and creates no public share.
6. Send one attachment from inline compose and another from popup compose.
   Wait for each upload to finish. Compare each decoded MIME attachment in
   the received messages with its original file. Use **Save to Nextcloud**
   to save a received attachment to a new folder and verify its contents.
7. Allow SOGo pop-ups. In Files, choose **Send by email** and test both
   **Attachment** and **Share link** with **Open draft**. Confirm Files
   stays open and the primary mail account's new draft contains the expected
   attachment or link. Verify a file over the attachment limit offers only
   link sharing. Revoke test links in Nextcloud even if you discard the draft.
8. [Disconnect the test accounts](operations.md#disconnect-and-mailbox-reassignment)
   and confirm the grants were revoked.
