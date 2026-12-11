"""Emit the deployment digest for a tagged SOGo Files source tree."""

import argparse
import hashlib
import json
import re
from pathlib import Path


DEPLOYED_FILES = (
    "backend/app.py",
    "backend/sogo_session.py",
    "backend/store.py",
    "frontend/files.css",
    "frontend/files.js",
)


def release_digest(source_dir: Path) -> str:
    """Hash the deployed files in the order expected by the deployment tooling.

    Args:
        source_dir: Root of the source tree to hash.

    Returns:
        SHA-256 of the newline-separated lowercase hexadecimal file digests.

    Raises:
        OSError: If a deployed file cannot be read.
        RuntimeError: If the source tree contains a cyclic link at a required path.
        ValueError: If a deployed file is outside the source root or is not regular.
    """
    root = source_dir.resolve(strict=True)
    file_hashes = []
    for name in DEPLOYED_FILES:
        path = (root / name).resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError(f"Expected a regular release file inside the source root: {name}")
        with path.open("rb") as source:
            file_hashes.append(hashlib.file_digest(source, "sha256").hexdigest())
    return hashlib.sha256("\n".join(file_hashes).encode("ascii")).hexdigest()


def main() -> None:
    """Validate release identifiers and print the completed manifest to stdout."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--commit-sha", required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", args.tag):
        parser.error("--tag must use vX.Y.Z format")
    if not re.fullmatch(r"[0-9a-f]{40}", args.commit_sha):
        parser.error("--commit-sha must contain exactly 40 lowercase hexadecimal characters")

    try:
        digest = release_digest(args.source_dir)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Could not read release input: {error}\n")
    print(json.dumps({"tag": args.tag, "commit_sha": args.commit_sha, "sogo_files_release_sha256": digest}))


if __name__ == "__main__":
    main()
