# Nextcloud Files for SOGo

**Preview and attach Nextcloud files without leaving your SOGo draft.**

Choose **Attach from Files** to send a copy without saving it to your computer first.
To keep control of access, create an expiring link in the **Files** tab and paste it
into your message. You can revoke the link later in Nextcloud.

The integration works with SOGo 5.12.4's existing composer and mail transport.
Nextcloud enforces file permissions and sharing policies.

[Try it locally](#try-it-locally) · [Check compatibility](#compatibility-and-requirements) · [Install](docs/installation.md)

![Choosing a Nextcloud file from the SOGo composer](docs/images/composer.png)

## Features

- **Browse files** in personal and team folders, or open Favorites, Recent and Shares.
- **Check the contents** of text files, images and supported documents before attaching them.
- **Share a read-only link** with an expiration date and optional password, subject to Nextcloud policy.
- **Connect accounts with different usernames** through Nextcloud Login Flow v2.

![Browsing Nextcloud in the SOGo Files tab](docs/images/files.png)

See the [user guide](docs/features.md) for account linking, sidebar views and preview limits.

## Try it locally

From the repository root, start the disposable preview with Docker Compose.

```sh
docker compose -f dev/compose.yml up --build -d --wait
```

1. Open [local SOGo](http://127.0.0.1:8784/) and sign in as
   `alex@one.test` with password `testPasswordForDocker`.
2. Select the Nextcloud icon in the toolbar to browse sample files.
3. Open **Mail**, create a draft and choose **Attach from Files**.
   Preview a file, attach it and check that it appears in the draft.

The preview runs packaged SOGo and the local Files API with simulated Nextcloud
data and an isolated mail server. Outbound mail is disabled. Restarting resets
the demo account and mail data. To remove the preview, run

```sh
docker compose -f dev/compose.yml down
```

## How it works

The integration adds JavaScript and CSS to the existing SOGo interface and runs
a separate Python service. You can keep your SOGo package and mail transport
without maintaining a source fork.

```mermaid
flowchart LR
    UI["SOGo in the browser"] -->|Files API| Bridge["Python bridge"]
    Bridge -->|Session check| SOGo["SOGo server"]
    Bridge -->|WebDAV and OCS| NC["Nextcloud"]
    Bridge -->|Encrypted credentials| DB["MySQL or MariaDB"]
    UI -->|Draft upload| SOGo
    SOGo -->|Send| SMTP["Existing mail transport"]
```

The bridge checks the SOGo session on every request. Nextcloud enforces file
permissions and sharing rules. For attachments, the browser fetches the original
through the bridge and hands it to SOGo's uploader for the selected draft.

## Compatibility and requirements

- **SOGo 5.12.4** tested with native web login, full mailbox addresses and URL
  username encryption disabled. Verify that native session cleanup is scheduled.
- **Nextcloud** over HTTPS with Login Flow v2. Each primary SOGo mailbox can
  link one account on the configured server.
- **Bridge** running CPython 3.12 with one worker, a dedicated MySQL or MariaDB
  database and a reverse proxy on the public SOGo HTTPS origin.

For custom authentication or a different SOGo version, check the
[session assumptions](docs/architecture.md) and run the [packaged probe](tests/packaged_sogo/README.md)
against your target version before deployment.

## Installation

[Verify a release](docs/releases.md), provision the database and configure the
bridge. The [native installation guide](docs/installation.md) covers systemd,
Nginx, SOGo frontend assets and checks with a real Nextcloud account.

## Documentation

| Task | Guide |
| --- | --- |
| Browse, attach or share files | [Using Files](docs/features.md) |
| Review authentication and data flow | [Architecture](docs/architecture.md) |
| Install and validate the service | [Installation](docs/installation.md) |
| Reassign mailboxes, back up or restore data | [Operations](docs/operations.md) |
| Verify or publish a release | [Releases](docs/releases.md) |

## Development and testing

See [Contributing](CONTRIBUTING.md) to run the Python, MariaDB and Chromium
tests, work on the preview or update dependencies.

## License

[MIT](LICENSE)
