#!/usr/bin/env bash
# Stage a release only after its tag, manifest and deployed bytes match approval.
set -euo pipefail

fail() {
    # Reserve stdout for verified deployment inputs.
    printf '%s\n' "$1" >&2
    exit 1
}

[[ $# == 3 ]] || fail 'Usage: verify-release.sh TAG COMMIT_SHA DEPLOYMENT_SHA256'
tag=$1
commit=$2
digest=$3
[[ $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail 'Expected tag vX.Y.Z'
[[ $commit =~ ^[0-9a-f]{40}$ ]] || fail 'Expected a full lowercase commit SHA'
[[ $digest =~ ^[0-9a-f]{64}$ ]] || fail 'Expected a lowercase SHA-256 digest'

api=${GITHUB_API_URL-https://api.github.com}
server=${GITHUB_SERVER_URL-https://github.com}
[[ $api == https://api.github.com ]] || fail 'Unexpected GITHUB_API_URL'
[[ $server == https://github.com ]] || fail 'Unexpected GITHUB_SERVER_URL'
repo=pavelsg/sogo-files
scripts=$(cd "$(dirname "$0")" && pwd -P)
workdir=$(mktemp -d "${TMPDIR:-/tmp}/sogo-files.XXXXXXXXXX")
trap 'rm -rf -- "$workdir"' EXIT

download() {
    # Release assets redirect to GitHub storage. Require HTTPS throughout.
    curl -q --proto '=https' --max-time 120 -fsSL "$1" -o "$workdir/$2"
}

download "$api/repos/$repo/commits/refs%2Ftags%2F$tag" commit.json
jq -se --arg sha "$commit" 'length == 1 and .[0].sha == $sha' "$workdir/commit.json" >/dev/null \
    || fail 'Tag does not point to the approved commit'

download "$server/$repo/releases/download/$tag/sogo-files-release.json" release.json
jq -se --arg tag "$tag" --arg sha "$commit" --arg digest "$digest" \
    'length == 1 and (.[0] | .tag == $tag and .commit_sha == $sha and .sogo_files_release_sha256 == $digest)' \
    "$workdir/release.json" >/dev/null || fail 'Release manifest does not match approval'

download "$server/$repo/archive/$commit.tar.gz" source.tar.gz
python3.12 -I -m tarfile --extract "$workdir/source.tar.gz" "$workdir/unpacked" --filter data
shopt -s dotglob nullglob
roots=("$workdir"/unpacked/*)
[[ ${#roots[@]} == 1 && -d ${roots[0]} && ! -L ${roots[0]} ]] || fail 'Expected one source directory'

# Run the trusted checkout's manifest generator, never code from the archive.
python3.12 -I "$scripts/release_manifest.py" --source-dir "${roots[0]}" --tag "$tag" --commit-sha "$commit" \
    | jq -e --arg digest "$digest" '.sogo_files_release_sha256 == $digest' >/dev/null \
    || fail 'Extracted files do not match the approved deployment digest'

printf 'sogo_files_release_dir=%s\nsogo_files_release_sha256=%s\n' "${roots[0]}" "$digest"
trap - EXIT
