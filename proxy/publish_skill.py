# SPDX-License-Identifier: GPL-3.0-or-later
"""Stage and explicitly approve an exact Agent Skill from an operator-owned Git checkout."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from sqlalchemy.exc import IntegrityError

from backend import db, skill_safety, skill_snapshots
from backend.skill_snapshots import BundleError

_LOCAL_GIT_ENV = {"GIT_ALLOW_PROTOCOL": "", "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"}


def _git_command(repo: Path, args: tuple[str, ...]) -> list[str]:
    return [shutil.which("git") or "/usr/bin/git", "--no-replace-objects", "-C", str(repo), *args]


def _git(repo: Path, *args: str) -> bytes:
    return subprocess.run(  # noqa: S603 - fixed Git subcommands, validated revision and paths
        _git_command(repo, args),
        capture_output=True,
        check=True,
        timeout=30,
        env={**os.environ, **_LOCAL_GIT_ENV},
    ).stdout


def _inventory(repo: Path, tree: str) -> list[bytes]:
    # An untrusted tree may contain millions of entries even if its tiny files fit the byte limit.
    command = _git_command(repo, ("ls-tree", "-r", "-z", "-l", tree))
    budget = skill_safety.MAX_REVIEW_FILES * (4 * skill_safety.MAX_PATH_CHARS + 128)
    with subprocess.Popen(  # noqa: S603 - fixed local Git plumbing, no shell
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={**os.environ, **_LOCAL_GIT_ENV},
    ) as process:
        blob = process.stdout.read(budget + 1)
        if len(blob) > budget:
            process.kill()
            msg = "skill inventory exceeds the bounded path budget"
            raise BundleError(msg)
        if process.wait(timeout=30):
            msg = "Git could not enumerate the requested skill root"
            raise BundleError(msg)
    return blob.rstrip(b"\0").split(b"\0") if blob else []


def _origin(raw: str) -> str:
    remote = re.fullmatch(r"git@([\w.-]+):([\w./-]+)", raw)
    if remote:
        raw = f"https://{remote[1]}/{remote[2]}"
    parsed = urlsplit(raw)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.netloc != parsed.hostname
        or parsed.query
        or parsed.fragment
        or not re.fullmatch(r"/[\w.-]+(?:/[\w.-]+)+/?", parsed.path)
        or any(part in {".", ".."} for part in parsed.path.split("/"))
    ):
        msg = "source must be an HTTPS Git repository URL without credentials"
        raise BundleError(msg)
    return f"https://{parsed.hostname}{parsed.path.rstrip('/').removesuffix('.git')}"


def read_git_bundle(repo: Path, root: str, revision: str, source: str) -> skill_snapshots.Bundle:
    """Read only Git objects from the supplied commit, including nested skill files."""
    if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", revision):
        msg = "revision must be a full lowercase Git commit ID"
        raise BundleError(msg)
    if (
        not root
        or str(PurePosixPath(root)) != root
        or root.startswith(("/", "-"))
        or any(part in {"..", ".", ".git"} for part in root.split("/"))
        or ":" in root
        or "\\" in root
    ):
        msg = "root must be a canonical repository-relative directory"
        raise BundleError(msg)
    source = _origin(source)
    if _origin(_git(repo, "remote", "get-url", "origin").decode().strip()) != source:
        msg = "repository checkout origin differs from the declared source"
        raise BundleError(msg)
    if _git(repo, "cat-file", "-t", revision) != b"commit\n":
        msg = "revision does not identify a commit"
        raise BundleError(msg)
    entries = _inventory(repo, f"{revision}:{root}")
    if len(entries) > skill_safety.MAX_REVIEW_FILES:
        msg = "skill inventory exceeds the extension file limit"
        raise BundleError(msg)
    files = {}
    total = 0
    for entry in entries:
        meta, raw_path = entry.split(b"\t", 1)
        mode, kind, oid, size = meta.split()
        if mode not in {b"100644", b"100755"} or kind != b"blob":
            msg = "skill contains a symlink, submodule or non-regular file"
            raise BundleError(msg)
        path = raw_path.decode()
        total += int(size)
        if total > skill_safety.MAX_REVIEW_BYTES:
            msg = "skill inventory exceeds the extension byte limit"
            raise BundleError(msg)
        files[path] = _git(repo, "cat-file", "blob", oid.decode("ascii"))
    return skill_snapshots.build_bundle(source, root, revision, files)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-dir", required=True, type=Path)
    parser.add_argument("--root", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--revision", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-only", action="store_true", help="inspect and hash, with no database access")
    mode.add_argument("--approve-digest")
    mode.add_argument("--withdraw-digest")
    parser.add_argument("--reviewer", default="")
    parser.add_argument("--tool", action="append", default=[])
    parser.add_argument("--require-configured-db", action="store_true", help="always required for database writes")
    args = parser.parse_args(argv)
    try:
        bundle = read_git_bundle(args.repo_dir, args.root, args.revision, args.source)
        skill = bundle.snapshot
        status = "checked"
        if not args.check_only:
            url = os.environ.get("TOOLHUB_DB_URL")
            if not url:
                msg = "TOOLHUB_DB_URL must be configured for skill writes"
                raise BundleError(msg)
            db.configure(url)
            db.init_schema()
            with db.session_scope() as session:
                if args.withdraw_digest is not None:
                    skill_snapshots.withdraw(session, skill.artifact_id, args.withdraw_digest, args.reviewer)
                    status = "withdrawn"
                else:
                    status = skill_snapshots.store(
                        session, bundle, approve_digest=args.approve_digest, reviewer=args.reviewer, tools=args.tool
                    )
        sys.stdout.write(
            json.dumps(
                {
                    "artifact_id": skill.artifact_id,
                    "uri": skill.uri,
                    "content_sha256": skill.digest,
                    "revision": skill.revision,
                    "status": status,
                    "analysis": skill.analysis,
                },
                ensure_ascii=False,
            )
            + "\n"
        )
    except IntegrityError:
        parser.exit(1, "Concurrent skill publication conflicted; retry the exact reviewed revision.\n")
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Skill publication failed: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
