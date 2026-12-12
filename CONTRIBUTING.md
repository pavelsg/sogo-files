# Developing SOGo Files

## Work on the interface

Start the [local browser preview](README.md#try-it-locally) from a checkout.
Reload the page after editing `frontend/`. The bridge automatically reloads
after Python changes in `backend/` and `dev/`. Restarting the instance resets
the demo account and mail data.

The root [Dockerfile](Dockerfile) builds a separate development image. Its
default listener setting works when the bridge shares SOGo's network namespace.
For separate containers or hosts, set `SOGO_INTERNAL_ORIGIN` to a trusted HTTPS
listener reachable from the bridge. Keep `PUBLIC_ORIGIN` set to the URL users visit.

## Run the fast checks

Use CPython 3.12 and Node.js from the repository root. The release verification
tests also need Bash and jq. They simulate GitHub downloads locally.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-test.txt
python -m pytest -q
node --check frontend/files.js
```

The Python tests mock upstream services. The persistence and browser tests
require the additional setup below.

## Run with MariaDB and Chromium

With the virtual environment active and Docker Compose available, run

```sh
python -m playwright install chromium
docker compose up -d --wait mariadb
CHROMIUM_PATH="$(python - <<'PY'
from playwright.sync_api import sync_playwright

with sync_playwright() as playwright:
    print(playwright.chromium.executable_path)
PY
)"
CHROMIUM_PATH="$CHROMIUM_PATH" RUN_BROWSER_TESTS=1 \
  SOGO_FILES_TEST_MYSQL_DSN='mysql://sogo_files:local-fixture-only@127.0.0.1:53306/sogo_files?tls=disabled' \
  python -m pytest -q
docker compose down
```

Use only an empty disposable database for these tests. The root Compose file
starts MariaDB on loopback port 53306. The browser tests exercise the file
input in a mock SOGo composer. Check the real Angular upload and received
MIME bytes separately using the [installation checks](docs/installation.md#6-verify-the-installation).

## Verify SOGo compatibility

The [packaged session probe](tests/packaged_sogo/README.md) runs its own MariaDB
independently of the Compose database. Run it when changing session handling
or testing a different SOGo package. [GitHub Actions](.github/workflows/ci.yml)
runs this probe and the full test suite before [publishing releases](docs/releases.md).

## Refresh pinned dependencies

Update the corresponding `.in` file and regenerate runtime pins first so the
test dependencies resolve against them.

```sh
uv pip compile --python-version 3.12 --universal --upgrade requirements.in -o requirements.txt
uv pip compile --python-version 3.12 --universal --upgrade requirements-test.in -o requirements-test.txt
```
