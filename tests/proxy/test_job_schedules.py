# SPDX-License-Identifier: GPL-3.0-or-later
"""Scheduling invariants between jobs that write the same tables.

Two jobs can each be correct and still page an operator hourly if one starts
inside the window the other holds locks for. That is not visible in either
job's own file, so it is asserted here against jobs.yaml.
"""

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "proxy"))

from backend import job_catalog  # noqa: E402

#: The long writer, and the hourly jobs that write the tables it writes.
#: `projection-refresh` rebuilds the identity projection: one measured pass
#: took 28.8 minutes and rewrote 3,379 `person_identifiers` rows, 23% of the
#: table, in a single burst.
LONG_WRITER = "projection-refresh"
PERSON_TABLE_HOURLY_JOBS = ("people-identity-reconcile",)
PROJECTION_MAX_MEASURED_SECONDS = 28.8 * 60


def _start_minute(schedule: str) -> int:
    """Return the fixed minute a schedule starts on."""
    minute = schedule.split()[0]
    assert minute.isdigit(), f"expected a fixed minute, got {schedule!r}"
    return int(minute)


@pytest.fixture(scope="module")
def declared():
    return {job.name: job for job in job_catalog.load()}


@pytest.mark.parametrize("name", PERSON_TABLE_HOURLY_JOBS)
def test_projection_refresh_finishes_before_the_next_measured_identity_pass(name, declared):
    """A :00 start follows the :33 identity job and clears its next measured run.

    Production logs showed every :41 projection run deferring because the
    identity job was still active. The observed projection maximum is 28.8m;
    starting at :00 leaves four minutes before the next :33 identity run. The
    projection lock still protects an outlier by deferring the overlapping
    stage, and this assertion makes the measured schedule margin explicit.
    """
    writer, job = declared[LONG_WRITER], declared[name]
    writer_start = _start_minute(writer.schedule)
    identity_start = _start_minute(job.schedule)
    assert writer_start == 0, f"{LONG_WRITER} must start at :00, after the previous :33 identity run"
    available_seconds = (identity_start - writer_start) * 60
    assert PROJECTION_MAX_MEASURED_SECONDS < available_seconds, (
        f"{LONG_WRITER}'s measured {PROJECTION_MAX_MEASURED_SECONDS / 60:.1f}m pass "
        f"does not clear {name}'s :{identity_start:02d} start from :{writer_start:02d}"
    )


def test_the_long_writers_window_still_leaves_an_hourly_slot_free(declared):
    """Keep the timeout below one period of every colliding hourly writer.

    A several-hour timeout would let one projection run overlap multiple hourly
    identity passes even though the projection itself is scheduled less often.
    """
    writer = declared[LONG_WRITER]
    assert writer.timeout_seconds > 0
    hourly_period = min(declared[name].expected_interval_minutes for name in PERSON_TABLE_HOURLY_JOBS)
    occupied = math.ceil(writer.timeout_seconds / 60) + 1
    assert occupied < hourly_period, (
        f"{LONG_WRITER}'s timeout can span multiple {hourly_period}-minute identity periods"
    )
