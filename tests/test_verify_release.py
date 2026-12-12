"""Exercise the operator verifier offline using real manifests and archives."""

import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from scripts.release_manifest import DEPLOYED_FILES, release_digest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verify-release.sh"
TAG = "v1.2.3"
COMMIT = "a" * 40


@pytest.fixture
def release(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Replace curl with exact GitHub URL fixtures and stage a trusted source."""
    source = tmp_path / "source"
    for filename in DEPLOYED_FILES:
        path = source / filename
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(filename)
    (source / "scripts").mkdir()
    (source / "scripts/release_manifest.py").write_text("raise SystemExit(1)")
    manifest = {"tag": TAG, "commit_sha": COMMIT, "sogo_files_release_sha256": release_digest(source)}
    (tmp_path / "approved").write_text(manifest["sogo_files_release_sha256"])
    (tmp_path / "release.json").write_text(json.dumps(manifest))
    (tmp_path / "commit.json").write_text(json.dumps({"sha": COMMIT}))
    curl = tmp_path / "curl"
    curl.write_text(f"""#!/bin/sh
set -eu
while [ "$#" -gt 3 ]; do shift; done
case "$1" in
    https://api.github.com/repos/pavelsg/sogo-files/commits/refs%2Ftags%2F{TAG}) input=commit.json ;;
    https://github.com/pavelsg/sogo-files/releases/download/{TAG}/sogo-files-release.json) input=release.json ;;
    https://github.com/pavelsg/sogo-files/archive/{COMMIT}.tar.gz) input=source.tar.gz ;;
    *) exit 2 ;;
esac
cp "$input" "$3"
""")
    curl.chmod(0o700)
    (tmp_path / "python3.12").symlink_to(sys.executable)
    (tmp_path / "stage").mkdir()
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("TMPDIR", str(tmp_path / "stage"))
    monkeypatch.delenv("GITHUB_API_URL", raising=False)
    monkeypatch.delenv("GITHUB_SERVER_URL", raising=False)
    return tmp_path


def verify(release: Path, tag: str = TAG, extra_root: bool = False) -> subprocess.CompletedProcess[str]:
    """Package the current fixture and run the verifier against its approved record."""
    with tarfile.open(release / "source.tar.gz", "w:gz") as archive:
        archive.add(release / "source", arcname="source")
        if extra_root:
            archive.add(release / "release.json", arcname=".hidden")
    return subprocess.run(
        ["bash", str(SCRIPT), tag, COMMIT, (release / "approved").read_text()],
        cwd=release,
        text=True,
        capture_output=True,
        check=False,
    )


def test_stages_verified_release(release: Path) -> None:
    """Print exactly the two Ansible settings and leave staged bytes available."""
    result = verify(release)
    assert result.returncode == 0, result.stderr
    (staged,) = (release / "stage").iterdir()
    root = staged / "unpacked/source"
    assert result.stdout.splitlines() == [
        f"sogo_files_release_dir={root}",
        f"sogo_files_release_sha256={release_digest(root)}",
    ]


@pytest.mark.parametrize("failure", ["tag", "commit", "manifest", "extra_root", "content", "origin"])
def test_failed_verification_discards_staging(
    release: Path, failure: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reject unapproved inputs without printing or retaining a deployment path."""
    if failure == "commit":
        (release / "commit.json").write_text('{"sha":"changed"}')
    if failure == "manifest":
        (release / "release.json").write_text("{}")
    if failure == "content":
        (release / "source/frontend/files.js").write_text("modified")
    if failure == "origin":
        monkeypatch.setenv("GITHUB_SERVER_URL", "http://example.org")
    result = verify(release, tag="../unexpected" if failure == "tag" else TAG, extra_root=failure == "extra_root")
    assert result.returncode != 0
    if failure == "content":
        assert "Extracted files do not match" in result.stderr
    assert result.stdout == ""
    assert not list((release / "stage").iterdir())
