# SPDX-License-Identifier: GPL-3.0-or-later
"""Private atomic publication of a completed ToolsDB dump."""

import gzip
import os
import subprocess
from pathlib import Path


def test_private_backup_survives_compressor_failure(tmp_path):
    destination = tmp_path / "backups"
    binaries = tmp_path / "bin"
    binaries.mkdir()
    dump = binaries / "mariadb-dump"
    dump.write_text("#!/bin/sh\necho 'test database snapshot'\n")
    dump.chmod(0o700)
    date = binaries / "date"
    date.write_text("#!/bin/sh\necho 20261201-0200\n")
    date.chmod(0o700)
    env = {
        **os.environ,
        "PATH": str(binaries) + ":/usr/bin:/bin",
        "TOOLHUB_DB_NAME": "test_db",
        "TOOLHUB_BACKUP_DIR": str(destination),
    }
    script = Path(__file__).resolve().parents[2] / "tools" / "backup-db.sh"
    assert subprocess.run(["sh", str(script)], env=env, check=False).returncode == 0
    archive = next(destination.glob("*.gz"))
    previous = archive.read_bytes()
    assert gzip.decompress(previous) == b"test database snapshot\n"
    assert archive.stat().st_mode & 0o077 == 0
    compressor = binaries / "gzip"
    compressor.write_text("#!/bin/sh\necho partial\nexit 1\n")
    compressor.chmod(0o700)
    assert subprocess.run(["sh", str(script)], env=env, check=False).returncode != 0
    assert list(destination.iterdir()) == [archive]
    assert archive.read_bytes() == previous
