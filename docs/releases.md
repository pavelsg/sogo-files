# Tagged releases

## Verify a release before deployment

Open the [GitHub release](https://github.com/pavelsg/sogo-files/releases) and
inspect its attached `sogo-files-release.json`. Record the approved `tag`,
`commit_sha` and `sogo_files_release_sha256` in your deployment record.
The commit is a full 40-character lowercase SHA. The digest is a 64-character
lowercase SHA-256 value. The verifier compares the download with this record.
Taking all three values from an unreviewed download bypasses that approval.

On the operator machine, use a trusted checkout with Bash, curl, jq and
CPython 3.12 on the path. Set the three shell variables below from the
approved record and run from the checkout root.

```sh
bash scripts/verify-release.sh "$APPROVED_TAG" "$APPROVED_COMMIT" "$APPROVED_DIGEST"
```

The [verifier](../scripts/verify-release.sh) checks the remote tag and
manifest, downloads the source archive by immutable commit, then recomputes
the deployment digest with the trusted checkout's
[manifest generator](../scripts/release_manifest.py). It targets the public
`pavelsg/sogo-files` repository and rejects GitHub URL overrides pointing elsewhere.

On success, use the printed `sogo_files_release_dir` and
`sogo_files_release_sha256` as Ansible variables. The role verifies the files
again before installing the native systemd service. For a manual installation,
use the printed source directory in the [installation guide](installation.md).
The source is staged in a private temporary directory. Remove that directory
after deployment.

## What the digest covers

GitHub can regenerate a compressed archive for the same commit. The deployment
digest covers the raw bytes of these five files, in order.

1. `backend/app.py`
2. `backend/sogo_session.py`
3. `backend/store.py`
4. `frontend/files.css`
5. `frontend/files.js`

The generator joins their lowercase SHA-256 hex digests with four newline
characters and hashes the resulting ASCII string without a trailing newline.
Review any additional files you use, including installation scripts and
dependency lists, against the approved commit.

## Publish a release

Push a new `vX.Y.Z` tag on a commit containing the
[release workflow](../.github/workflows/ci.yml). Publishing waits for
**Python, MariaDB and Chromium** and **Packaged SOGo session probe** to pass
on the tagged commit. GitHub provides the source tar.gz and the workflow
attaches the manifest. Use a new version for corrections to a published
release. Deployment is a separate operator action.
