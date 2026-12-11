"""Exercise the release manifest CLI with standalone source fixtures."""

import json
import subprocess
import sys
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "release_manifest.py"
COMMIT = "0123456789abcdef0123456789abcdef01234567"
FILE_INPUTS = (
    ("backend/app.py", b""),
    ("backend/sogo_session.py", b"session\r\n"),
    ("backend/store.py", b"store\0"),
    ("frontend/files.css", b"\xff\xfe"),
    ("frontend/files.js", b"const x = 1;\n"),
)


@pytest.fixture
def source_dir(tmp_path: Path) -> Path:
    """Create distinct byte sequences to detect reordering or text conversion."""
    for name, content in FILE_INPUTS:
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(content)
    return tmp_path


def run_manifest(source_dir: Path, tag: str = "v0.1.0", sha: str = COMMIT) -> subprocess.CompletedProcess[str]:
    """Collect the CLI's exit status and separate output streams."""
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--source-dir", str(source_dir), "--tag", tag, "--commit-sha", sha],
        capture_output=True,
        text=True,
        check=False,
    )


def test_manifest_matches_known_digest(source_dir: Path) -> None:
    """Verify all output fields against a digest calculated independently with OpenSSL."""
    (source_dir / "README.md").write_text("Undeployed content")
    result = run_manifest(source_dir)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "tag": "v0.1.0",
        "commit_sha": COMMIT,
        "sogo_files_release_sha256": "61279a95d898bc3365fbe675c022fd127055cd9c1fa46a56d71d9d1dad9d31fd",
    }


@pytest.mark.parametrize("filename", [name for name, _ in FILE_INPUTS])
def test_manifest_requires_each_input(source_dir: Path, filename: str) -> None:
    """Report any missing file and emit no partial manifest."""
    (source_dir / filename).unlink()
    result = run_manifest(source_dir)
    assert result.returncode != 0
    assert result.stdout == ""
    assert filename in result.stderr


def test_manifest_requires_a_regular_file(source_dir: Path) -> None:
    """Reject a directory in place of a deployed file."""
    path = source_dir / "frontend/files.js"
    path.unlink()
    path.mkdir()
    result = run_manifest(source_dir)
    assert result.returncode != 0
    assert result.stdout == ""
    assert "frontend/files.js" in result.stderr


@pytest.mark.parametrize(
    ("tag", "sha", "option"),
    [
        ("v1.0.0-rc.1", COMMIT, "--tag"),
        ("v1.0.0.0", COMMIT, "--tag"),
        ("1.0.0", COMMIT, "--tag"),
        ("v1.0.0", COMMIT.upper(), "--commit-sha"),
        ("v1.0.0", COMMIT[:-1], "--commit-sha"),
        ("v1.0.0", "z" * 40, "--commit-sha"),
    ],
)
def test_manifest_rejects_invalid_identifiers(source_dir: Path, tag: str, sha: str, option: str) -> None:
    """Report malformed identifiers before emitting any release metadata."""
    result = run_manifest(source_dir, tag, sha)
    assert result.returncode != 0
    assert result.stdout == ""
    assert option in result.stderr
