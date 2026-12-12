# Nextcloud Files for SOGo

Attach a Nextcloud file to a SOGo email, share an expiring link, or save a
received attachment back to Nextcloud. You can do all three without saving
a temporary copy to your computer.

**No SOGo source changes required.** SOGo loads the Files interface through
`SOGoUIAdditionalJSFiles` and handles drafts and mail delivery. A Python
bridge checks the SOGo session and accesses Nextcloud with each user's
own permissions.

[Deployment fit](#deployment-fit) · [Install on SOGo](docs/installation.md) · [User guide](docs/features.md) ·
[Architecture](docs/architecture.md) · [Run the tests](CONTRIBUTING.md)

![SOGo composer with the Nextcloud gallery open and an Attach button on each file](docs/images/composer.png)

## Send your first file

1. In **SOGo Preferences → Nextcloud**, select **Connect Nextcloud**, then
   **Open Nextcloud authorization**. Approve access and return to SOGo.
2. Open a mail draft and choose **Attach from Files**. Search by filename
   across your account or limit the search to the current folder and its
   subfolders.
3. Double-click a file to attach a copy. To keep control over future access,
   choose **Share link** from the file's menu in List view, set an expiration
   and select **Create and insert link**.
4. Review the draft, wait for any upload to finish and send it as usual.

Already browsing the **Files** tab? Choose **Send by email** on a file to
start a new draft with an attachment or a read-only public link. For files
above your attachment limit, you can still share a link if Nextcloud allows it.

Public links stay active even if you discard the draft. You can revoke them
in Nextcloud. See the [user guide](docs/features.md) for password protection,
uploading files, opening folders in Nextcloud and saving received attachments.

## Deployment fit

- **SOGo** — Tested with 5.12.4 using native web login, full mailbox
  addresses and URL username encryption disabled. Verify that
  [session cleanup](docs/operations.md#session-expiry) runs on schedule.
- **Nextcloud** — One HTTPS server per deployment. Each primary SOGo
  mailbox links to one account through Login Flow v2. The Nextcloud username
  can differ from the mailbox address.
- **Bridge** — The documented setup uses Nginx, systemd, one Python 3.12
  FastAPI worker and a dedicated MySQL or MariaDB database. The bridge
  encrypts stored Nextcloud credentials with Fernet.

```mermaid
flowchart LR
    UI["SOGo Files in the browser"] -->|Same origin| Nginx
    Nginx -->|Unix socket| Bridge[FastAPI bridge]
    Bridge -->|Validate each session| SOGo
    Bridge -->|WebDAV and OCS| Nextcloud
    Bridge -->|Encrypted credentials| DB[(MySQL or MariaDB)]
```

[Check the session and data flows](docs/architecture.md) or
[install and verify the integration](docs/installation.md).

## Project resources

- [Verify a tagged release](docs/releases.md)
- [Manage accounts, backups and upgrades](docs/operations.md)
- [Develop and test locally](CONTRIBUTING.md)
- [MIT license](LICENSE)
