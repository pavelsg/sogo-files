#!/bin/bash
# Start the local-only IMAP service, Files API and browser proxy.
set -euo pipefail

if [[ ! -f /.dockerenv || ! -f /etc/sogo-files-local-preview ]]; then
  echo "Run the preview services only in the local preview container." >&2
  exit 1
fi

fixture=/run/sogo-files-preview
install -d -m 0755 "$fixture"
for mailbox in alex@one.test alex@two.test; do
  install -d -m 0700 -o sogo-preview-mail -g sogo-preview-mail "$fixture/mail/$mailbox"
done
mailbox_hash=$(openssl passwd -6 -salt sogofixture testPasswordForDocker)
install -m 0640 -o root -g dovecot /dev/null "$fixture/passwd"
cat >"$fixture/passwd" <<MAILBOXES
alex@one.test:{SHA512-CRYPT}${mailbox_hash}
alex@two.test:{SHA512-CRYPT}${mailbox_hash}
MAILBOXES
cat >"$fixture/dovecot.conf" <<'DOVECOT'
dovecot_config_version = 2.4.0
dovecot_storage_version = 2.4.0
protocols {
  imap = yes
}
listen = 127.0.0.1
ssl = no
log_path = /dev/stderr
auth_allow_cleartext = yes
auth_mechanisms = plain login
mail_home = /run/sogo-files-preview/mail/%{user}
mail_driver = maildir
mail_path = ~/Maildir
mail_uid = sogo-preview-mail
mail_gid = sogo-preview-mail

passdb passwd-file {
  passwd_file_path = /run/sogo-files-preview/passwd
}
userdb static {
}

namespace inbox {
  inbox = yes
  separator = /
  mailbox Drafts {
    auto = subscribe
    special_use = \Drafts
  }
  mailbox Sent {
    auto = subscribe
    special_use = \Sent
  }
  mailbox Trash {
    auto = subscribe
    special_use = \Trash
  }
}
DOVECOT

dovecot -F -c "$fixture/dovecot.conf" &
imap_pid=$!

export PYTHONPATH=/source
export PYTHONDONTWRITEBYTECODE=1
/opt/sogo-files-preview/bin/python -m uvicorn dev.mock_nextcloud:create_preview_app \
  --factory --host 127.0.0.1 --port 8000 --no-access-log \
  --reload --reload-dir /source/backend --reload-dir /source/dev &
api_pid=$!

# The HTTP server only signals readiness once SOGo, IMAP and the bridge answer.
python3 - <<'PY'
from collections.abc import Callable
import imaplib
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


def wait_for_service(check: Callable[[], None], label: str) -> None:
    """Wait briefly for a disposable service to finish booting.

    Args:
        check: Readiness check that raises when the service is unavailable.
        label: Service name used in failure messages.
    """
    deadline = monotonic() + 25
    while True:
        try:
            check()
            return
        except (OSError, imaplib.IMAP4.error) as error:
            if monotonic() >= deadline:
                raise RuntimeError(f"{label} did not become ready") from error
            sleep(0.25)


def check_imap() -> None:
    """Authenticate and confirm the test inbox is usable."""
    with imaplib.IMAP4('127.0.0.1', timeout=2) as server:
        server.login('alex@one.test', 'testPasswordForDocker')
        status, _ = server.select('INBOX')
        if status != 'OK':
            raise OSError('IMAP inbox is unavailable')


def check_sogo() -> None:
    """Open the native login page."""
    with urlopen('http://127.0.0.1:20000/SOGo/', timeout=2):
        pass


def check_files() -> None:
    """Confirm the real bridge rejects an anonymous request after startup."""
    try:
        with urlopen('http://127.0.0.1:8000/status', timeout=2):
            raise OSError('Files accepted an anonymous request')
    except HTTPError as error:
        if error.code != 401:
            raise


wait_for_service(check_imap, 'Dovecot')
wait_for_service(check_sogo, 'SOGo')
wait_for_service(check_files, 'Files API')
PY

python3 /source/dev/server.py &
proxy_pid=$!

# Any stopped service invalidates the fixture. The container init reaps its children.
wait -n "$imap_pid" "$api_pid" "$proxy_pid"
