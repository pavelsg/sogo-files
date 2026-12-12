# Publish and verify tagged releases

## Publish a version

Push a new `vX.Y.Z` tag on a commit containing the release workflow.
Publishing waits for **Python, MariaDB and Chromium** and **Packaged SOGo
session probe** to pass on the tagged commit. GitHub provides the source
tar.gz and the release attaches `sogo-files-release.json`. Use a new version
for corrections to a published release. Deployment is a separate operator action.

## Verify a release before installation

Open the version on [GitHub Releases](https://github.com/pavelsg/sogo-files/releases) and inspect the attached manifest. The JSON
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
