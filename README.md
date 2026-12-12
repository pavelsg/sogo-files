# SOGo Files integration

Adds a Files tab to SOGo 5.12.4 and an **Attach from Files** action in the composer. The Files sidebar uses SOGo’s theme and offers All files, Personal files, Recent, Favorites, Shares, Team folders, Tags, and an expandable Folder tree. Users connect their Nextcloud account with Login Flow v2, browse directories, download files, create sharing links, and attach files to messages. Nextcloud enforces file permissions and sharing policy. SOGo uploads attachments to the selected draft and sends mail through its existing transport.

Recent lists up to 100 files and empty folders from the last 14 days. It uses
upload and modification activity where the server supports it, with a
modified-date fallback. Team folders lists the group mounts visible to the
linked user when the Nextcloud Team folders app is enabled. Tags lists visible
system tags. Shares lists existing incoming, outgoing, and public-link shares
as file entries.

In the Files tab or **Attach from Files**, click the magnifying glass beside
the folder path and type part of a filename. Search covers all accessible
files by default. Inside a folder, select **This folder** to include only
that folder and its subfolders. List and Gallery show the parent path for
each match. Use the **Previous page** and **Next page** arrows to browse
50 results at a time. Changing the query or folder scope returns you to
page one. The back arrow beside the search field or **Escape** returns
you to the previous view.

Use **Gallery view** in the Files tab or attachment picker to browse the current
folder as cards. Gallery shows thumbnails when Nextcloud can generate them, and
uses file and folder icons for other entries. **List view** returns to the table
in the same folder. In List view, use the three-dot menu beside an entry to
download it or create a sharing link. In the Files tab, **Share link** opens a
dialog where you can set the expiry and optional password, then copy the link.
In the attachment picker, choose **Attach**
from the List menu or directly from a Gallery card. You can also double-click
a file in either view to attach it to the draft. In the attachment picker's List
view, choose **Share link** from the three-dot menu. Set the expiry and optional
password in the sharing dialog, then choose **Create and insert link** to add a
read-only public link to the draft. HTML messages display the filename as the
link text. Plain-text messages include the name and URL.

In the Files tab, open a folder and choose **Upload files** to select one or
more files. Uploads use the current folder in both List and Gallery. If a
filename already exists, that file is skipped and reported. Nextcloud enforces
folder permissions, file policies, and storage quotas. To create a destination
for an upload, choose **New folder**, enter its name, then open the new folder
and choose **Upload files**.

To save a received attachment, use the **Save to Nextcloud** icon beside
the attachment's Download button. Browse to a destination or use **New folder**,
then select **Save here**. The transfer uses the same upload limit and preserves
any existing file with the same name.

## Authentication and account linking

Open **SOGo Preferences → Nextcloud** to see the linked account, connect with
Nextcloud Login Flow v2, or disconnect. If you open settings from the attachment
picker, Preferences opens in another tab. Return to the draft and refresh the
picker after connecting. After upgrading SOGo, check that the Nextcloud section
opens directly and from the Preferences sidebar, and verify connect and
disconnect with a test account.

The browser calls `/SOGo/files-api/` on the SOGo origin. The native `0xHIGHFLYxSOGo` cookie is scoped to `/SOGo/`. On each Files API request the bridge sends only this cookie to `/SOGo/so/` on the listener configured by `SOGO_INTERNAL_ORIGIN`. It sets the WebObjects origin headers from `PUBLIC_ORIGIN`, the browser-facing HTTPS origin. It accepts a 302 only when the redirect resolves to a single full mailbox under `/SOGo/so/` on that public origin. The bridge never follows that redirect. The anonymous sign-in page does not authorize the API.

The packaged SOGo 5.12.4-1.2 fixture reproduced the mailbox redirect for two native SQL logins with the same local part and different domains. A signed-out request returned the login page, and the exact pre-logout cookie stopped authorizing requests after native logout. Separate sessions for the same mailbox received distinct cookies. The adapter depends on these web UI semantics. Re-run the packaged probe when upgrading SOGo. SOGo remains responsible for session expiry and invalidation. The fixture invalidated cookies with the packaged `sogo-tool expire-sessions` action. A one-minute `SOGoSessionTimeout` setting by itself still accepted the idle cookie after 70 seconds, and the packaged cleanup cron entry ships commented. Verify that native SOGo session cleanup is scheduled before enabling the bridge.

**Deployment assumptions**

- SOGo uses native web login with full mailbox addresses and leaves URL username encryption disabled. A custom authentication or URL format requires a new compatibility check.
- Each primary SOGo mailbox owns one Nextcloud connection. Compose identities and auxiliary IMAP accounts have no effect on that connection. Each user can authorize any Nextcloud account they control on the configured server. SOGo mailbox, Nextcloud login name, and Nextcloud internal user ID can all differ. WebDAV uses the internal ID. The Files tab shows that ID.
- The bridge runs one worker. Pending Login Flow v2 tokens are held in memory and scoped to the SOGo session that started the flow. A restart cancels pending flows. The dedicated MySQL database retains established links.
- A full mailbox address is the storage owner. Before reassigning an address, revoke the predecessor's Nextcloud grant and remove the saved row while the mailbox is inaccessible. Prefer using **Disconnect** before deprovisioning. If that is unavailable, an authorized database operator can delete the row whose `owner` is the full SOGo mailbox from the `sogo_files_accounts` table in the configured MySQL database and revoke the grant in Nextcloud separately. Apply this same check before reopening access after a database restore that predates deprovisioning.

## Tagged releases

Push a new `vX.Y.Z` tag on a commit containing the release workflow.
Publishing waits for **Python, MariaDB and Chromium** and **Packaged SOGo
session probe** to pass on the tagged commit. GitHub provides the source
tar.gz and the release attaches `sogo-files-release.json`. Use a new version
for corrections to a published release. Deployment is a separate operator action.

Open the version's GitHub Release and inspect the attached manifest. The JSON
fields are `tag`, `commit_sha` and `sogo_files_release_sha256`. Record the
intended tag, full lowercase commit SHA and approved deployment digest. The
digest covers the five deployed files listed below. GitHub can regenerate the
compressed archive for the same commit.

On the operator machine, set `APPROVED_TAG`, `APPROVED_COMMIT` and
`APPROVED_DIGEST` from that record. Run these commands from a trusted directory
using curl, jq and CPython 3.12. They check the tag on GitHub, download the
source by immutable commit, and verify the release metadata and extracted files.

```sh
set -eu
: "${APPROVED_TAG:?}" "${APPROVED_COMMIT:?}" "${APPROVED_DIGEST:?}"
repo=pavelsg/sogo-files
workdir=$(mktemp -d)
cd "$workdir"
curl -fsSL "https://api.github.com/repos/$repo/commits/refs%2Ftags%2F$APPROVED_TAG" -o commit.json
jq -e --arg sha "$APPROVED_COMMIT" '.sha == $sha' commit.json >/dev/null
curl -fsSL "https://github.com/$repo/releases/download/$APPROVED_TAG/sogo-files-release.json" -o release.json
jq -e --arg tag "$APPROVED_TAG" --arg sha "$APPROVED_COMMIT" --arg digest "$APPROVED_DIGEST" \
  '.tag == $tag and .commit_sha == $sha and .sogo_files_release_sha256 == $digest' release.json >/dev/null
curl -fsSL "https://github.com/$repo/archive/$APPROVED_COMMIT.tar.gz" -o source.tar.gz
python3.12 -I -m tarfile --extract source.tar.gz unpacked --filter data
set -- "$workdir"/unpacked/*
test "$#" -eq 1
test -d "$1"

python3.12 -I - "$1" "$APPROVED_DIGEST" <<'PY'
import hashlib
import sys
from pathlib import Path

root = Path(sys.argv[1])
files = (
    "backend/app.py",
    "backend/sogo_session.py",
    "backend/store.py",
    "frontend/files.css",
    "frontend/files.js",
)
hashes = [hashlib.sha256((root / name).read_bytes()).hexdigest() for name in files]
digest = hashlib.sha256("\n".join(hashes).encode("ascii")).hexdigest()
if digest != sys.argv[2]:
    raise SystemExit("Extracted files do not match the approved deployment digest")
PY

sogo_files_release_dir=$1
sogo_files_release_sha256=$APPROVED_DIGEST
printf 'sogo_files_release_dir=%s\nsogo_files_release_sha256=%s\n' \
  "$sogo_files_release_dir" "$sogo_files_release_sha256"
```

The verifier hashes each file's raw bytes in the order shown, then hashes the
five lowercase ASCII hex digests joined by four newline characters, with no
trailing newline. Set the Ansible variables `sogo_files_release_dir` and
`sogo_files_release_sha256` to the printed source root and approved digest.
The role verifies the files again before installing the native systemd service.

## Native deployment

Install the bridge where it can reach the trusted SOGo listener, the configured
MySQL or MariaDB server, and an HTTPS Nextcloud installation with Login Flow v2.
The example Nginx configuration connects to the bridge over a local Unix socket.

1. Provision a dedicated database and service login. Scope the login to the
   bridge's source address and its database. The bridge creates the
   `sogo_files_accounts` table on startup, so the login needs schema creation
   and read/write access within that database.
2. Stage a release at `/opt/sogo-files/current`. Create `.venv` there with
   CPython 3.12 and run `.venv/bin/python -m pip install -r requirements.txt`
   from the release directory to install the pinned runtime dependencies. Create the
   `sogo-files` system user and `sogo-files-proxy` group, or adapt the example
   unit to your service identities. Ensure the Nginx worker can traverse the
   socket directory by granting it membership in the proxy group. Restrict
   that group to the bridge and trusted proxy processes.
3. Create `/etc/sogo-files/service.env` with ownership `root:root` and mode
   `0600`. The source archive excludes environment files, including
   `.env.example`. Use the example below and replace the placeholders.
   Set `NEXTCLOUD_URL` to the canonical Nextcloud HTTPS base URL,
   including any base path. Set `PUBLIC_ORIGIN` to the browser-facing SOGo
   HTTPS origin, without a path. Set `SOGO_INTERNAL_ORIGIN` if the SOGo
   listener differs from the default below. Set `MYSQL_DSN` and generate a separate
   `CREDENTIAL_KEY` as described below.

   ```dotenv
   NEXTCLOUD_URL=https://cloud.example.com
   PUBLIC_ORIGIN=https://mail.example.com
   SOGO_INTERNAL_ORIGIN=http://127.0.0.1:20000
   MYSQL_DSN="mysql://sogo_files:REPLACE_WITH_DATABASE_PASSWORD@db.example.com:3306/sogo_files?tls=verify-identity"
   CREDENTIAL_KEY=REPLACE_WITH_GENERATED_FERNET_KEY
   ATTACHMENT_MAX_BYTES=15728640
   UPLOAD_MAX_BYTES=104857600
   ```

4. Install [the systemd unit](deploy/sogo-files.service.example) as
   `/etc/systemd/system/sogo-files.service`, then reload systemd and start the
   service. The example runs one worker on `/run/sogo-files/api.sock`.
5. Add [the Nginx locations](deploy/nginx-files.conf.example) to the server
   block that handles the public SOGo origin. They forward the SOGo cookie and
   strip the API prefix for the bridge. Add the separate upload location
   when upgrading from a deployment with only the general API location.
   Check the configuration with
   `nginx -t` before reloading. Restart Nginx if you changed its worker's group
   membership.
6. Run [the frontend installer](deploy/install-frontend.sh) with permission
   to write SOGo's resource directory. It defaults to
   `/usr/share/GNUstep/SOGo/WebServerResources` and accepts a different
   directory as its first argument. Merge [the script setting](deploy/sogo.conf.example)
   into the current SOGo configuration and restart SOGo. Serve `files.css`
   alongside `files.js`. If you version the asset path for caching, update the
   script path in SOGo to match.

`SOGO_INTERNAL_ORIGIN` defaults to `http://127.0.0.1:20000`. Set it to the
scheme and host of a listener you trust with SOGo session cookies. A port and
trailing slash are optional. The bridge appends `/SOGo/so/` itself. HTTP
requires a literal loopback IP address, such as `127.0.0.1` or `[::1]`.
For a separate host, use HTTPS, for example `https://sogo.example.com:8443`.
The listener's certificate must be valid for that host and trusted by HTTPX.

`MYSQL_DSN` is a `mysql://` URI with a percent-encoded password and an explicit
port. Use `?tls=verify-identity` for server verification, with an optional
`&ca=/absolute/path.pem` for a private CA. Use `?tls=disabled` only for an
explicitly trusted local or private transport. Generate the Fernet key from
the release's virtual environment:

```sh
/opt/sogo-files/current/.venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

With a disposable setup, verify that an anonymous request to
`/SOGo/files-api/status` returns HTTP 401. Sign in to two SOGo mailboxes and
link independently named Nextcloud accounts. Verify file and directory
browsing, breadcrumbs, downloaded bytes, and creation and revocation of a
sharing link. Compare a received MIME attachment with the original file
from both inline and popup compose. Leave enough room below SOGo and SMTP
message limits for MIME encoding when setting `ATTACHMENT_MAX_BYTES`. The bridge
limits concurrent attachment buffers based on this setting and returns HTTP
503 when capacity is busy. Ordinary downloads stream separately.

Set `ATTACHMENT_DEBUG_NOTICE=1` in the bridge's service environment and
restart the bridge to display the per-file limit in the attachment picker
and a temporary notice after Files hands an attachment to SOGo. Both are
hidden by default. The attachment limit is always enforced.

On disconnect, the bridge clears the local binding and attempts to revoke the Nextcloud app password. If Nextcloud cannot confirm revocation, the Nextcloud Preferences section points the user to Nextcloud security settings. Public shares have their own lifecycle and can be managed in Nextcloud.

## Backup and recovery

Schedule a logical backup of the bridge database with your MySQL or MariaDB
backup tooling. Back up the Fernet key separately from the database, and
protect both backups. Restore the database and its dedicated login to an
isolated server and verify that the bridge can decrypt an authorized test
binding with the recovered key. Reconcile departed and reassigned mailbox
owners before exposing restored data to users. Revoking a grant in Nextcloud
also invalidates any copy of that grant held in a backup.

## Local verification

Use CPython 3.12 and the pinned test dependencies. The Python suite uses mocked
upstreams. Supply an empty disposable MySQL or MariaDB database to exercise
real persistence.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-test.txt
python -m pytest -q
```

```sh
docker compose up -d --wait mariadb
SOGO_FILES_TEST_MYSQL_DSN='mysql://sogo_files:local-fixture-only@127.0.0.1:53306/sogo_files?tls=disabled' \
  python -m pytest -q
docker compose down
node --check frontend/files.js
```

The [packaged SOGo probe](tests/packaged_sogo/README.md) starts its own MariaDB
and runs independently of the Compose database. The browser fixture uses
Playwright and a mock SOGo composer. Run it with `RUN_BROWSER_TESTS=1` and
`CHROMIUM_PATH` pointing to Chromium. It verifies the file-input handoff.
Verify the real Angular upload and received MIME contents separately.

GitHub Actions runs the Python, MariaDB and Chromium tests and the packaged
SOGo probe. To refresh the dependency pins, update the corresponding
`.in` file and regenerate the runtime pins before the test pins.

```sh
uv pip compile --python-version 3.12 --universal --upgrade requirements.in -o requirements.txt
uv pip compile --python-version 3.12 --universal --upgrade requirements-test.in -o requirements-test.txt
```

The Dockerfile builds a development image. The default listener works when the
bridge container shares SOGo's network namespace. For separate containers or
hosts, set `SOGO_INTERNAL_ORIGIN` to a trusted HTTPS listener reachable from
the bridge container. Keep `PUBLIC_ORIGIN` set to the URL users visit.

## Upstream references

- [SOGo 5.12.4 root action](https://github.com/Alinto/sogo/blob/SOGo-5.12.4/UI/MainUI/SOGoRootPage.m#L704-L727)
- [SOGo custom JavaScript and content policy](https://www.sogo.nu/files/docs/SOGoInstallationGuide.html)
- [Nextcloud Login Flow v2 and app password revocation](https://docs.nextcloud.com/server/stable/developer_manual/client_apis/LoginFlow/index.html)
- [Nextcloud WebDAV](https://docs.nextcloud.com/server/stable/developer_manual/client_apis/WebDAV/basic.html)
- [Nextcloud OCS Share API](https://docs.nextcloud.com/server/stable/developer_manual/client_apis/OCS/ocs-share-api.html)
