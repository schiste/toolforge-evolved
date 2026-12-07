# SPDX-License-Identifier: GPL-3.0-or-later
"""Public status of the background workers that keep Evolved's data current."""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from backend import job_catalog, job_runs
from backend.models import JobRun, utcnow

# A schedule slips for ordinary reasons — contention, a slow upstream, a
# restart — so lateness alone is not a fault. Silence for many periods is:
# that is what a leaked lock or a tripped breaker looks like from outside,
# and what went unnoticed for ten days because nobody was looking.
LATE_PERIODS = 3
STALLED_PERIODS = 10
RECENT_RUNS = 10
GUARD_STALE_AFTER_SECONDS = 330

STATUS_HEALTHY = "healthy"
STATUS_FAILING = "failing"
STATUS_LATE = "late"
STATUS_STALLED = "stalled"
STATUS_UNKNOWN = "unknown"
STATUS_RUNNING = "running"
STATUS_INTERRUPTED = "interrupted"
STATUS_DISABLED = "disabled"


def _iso(value: datetime | None) -> str:
    return value.isoformat(timespec="seconds") + "Z" if value else ""


def _status(job: job_catalog.ScheduledJob, last: JobRun | None, minutes_since: float | None) -> str:
    """Classify one worker from its own schedule, never a global threshold.

    A minute-scheduled drain and a weekly audit are both healthy at wildly
    different silences, so every verdict is relative to that job's period.
    """
    if last is None or minutes_since is None:
        return STATUS_UNKNOWN
    period = job.expected_interval_minutes
    if period <= 0:
        return STATUS_FAILING if not last.succeeded else STATUS_UNKNOWN
    if minutes_since >= period * STALLED_PERIODS:
        # Nothing has executed in long enough that the schedule is not being
        # honoured at all. This is the state that must be impossible to miss.
        return STATUS_STALLED
    if not last.succeeded:
        return STATUS_FAILING
    if minutes_since >= period * LATE_PERIODS:
        return STATUS_LATE
    return STATUS_HEALTHY


def _guard_status(job: job_catalog.ScheduledJob, now: datetime) -> dict[str, Any]:
    """Read the job guard's shared heartbeat and breaker state when available.

    A hard-killed process cannot write a ``JobRun`` row. The guard lock is the
    evidence left behind: a recent heartbeat means a run is in progress, while
    an old heartbeat means that run was interrupted. The guard's state file is
    also authoritative for jobs disabled by its circuit breaker.
    """
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", job.name):
        return {}
    state_dir = Path(os.environ.get("TOOLHUB_JOB_GUARD_DIR") or Path.home() / ".toolhub-job-guard")
    state_file = state_dir / f"{job.name}.state"
    try:
        disabled = any(line.strip() == "disabled=1" for line in state_file.read_text(encoding="utf-8").splitlines())
    except (OSError, UnicodeError):
        disabled = False

    lock_dir = state_dir / f".{job.name}.lock"
    try:
        heartbeat_at = datetime.fromtimestamp(lock_dir.stat().st_mtime, tz=UTC).replace(tzinfo=None)
    except (OSError, OverflowError, ValueError):
        return {"status": STATUS_DISABLED} if disabled else {}

    heartbeat_age = max(0, round((now - heartbeat_at).total_seconds()))
    status = STATUS_INTERRUPTED if heartbeat_age >= GUARD_STALE_AFTER_SECONDS else STATUS_RUNNING
    try:
        started_epoch = int((state_dir / f".{job.name}.run").read_text(encoding="utf-8").strip())
        started_at = datetime.fromtimestamp(started_epoch, tz=UTC).replace(tzinfo=None)
    except (OSError, UnicodeError, ValueError, OverflowError):
        started_at = None
    return {
        "status": status,
        "current_run_started_at": started_at,
        "heartbeat_age_seconds": heartbeat_age,
    }


def _definitions() -> dict[str, str]:
    """How each status was decided, in the payload that reports it.

    Keyed by the STATUS_* constants so a state _status() can return can never
    ship without the page's explanation of it.
    """
    return {
        "recorded": "Only runs that executed are recorded; a skipped overlap is routine and is not a run.",
        STATUS_HEALTHY: (
            f"The most recent run succeeded, less than {LATE_PERIODS} of this job's own scheduled periods ago."
        ),
        STATUS_LATE: f"No run for {LATE_PERIODS} or more of this job's own scheduled periods.",
        STATUS_FAILING: (
            "The most recent recorded run exited non-zero. A live guard heartbeat, interrupted run, or disabled "
            "breaker is reported directly when that evidence is available."
        ),
        STATUS_STALLED: f"No run for {STALLED_PERIODS} or more periods, so the schedule is not being honoured.",
        STATUS_RUNNING: "The job guard has a recent heartbeat for a run that has not finished yet.",
        STATUS_INTERRUPTED: (
            f"The job guard lock has had no heartbeat for {GUARD_STALE_AFTER_SECONDS} seconds, "
            "so the guard cannot confirm that the run is still active or that it recorded a result."
        ),
        STATUS_DISABLED: "The job guard circuit breaker has disabled this worker after repeated failures.",
        STATUS_UNKNOWN: "No run has been recorded yet, which is expected for a newly added worker.",
    }


def _entry(
    job: job_catalog.ScheduledJob,
    last: JobRun | None,
    last_success_at: datetime | None,
    now: datetime,
) -> dict[str, Any]:
    """Describe one worker's identity and current standing, without its runs.

    Shared by the list and the per-worker page so the two can never disagree
    about a job's status: the page people open to understand a red row on the
    list must not compute red differently.
    """
    minutes_since = (now - last.started_at).total_seconds() / 60 if last else None
    guard = _guard_status(job, now)
    status = guard.get("status", _status(job, last, minutes_since))
    return {
        "name": job.name,
        "description": job.description,
        "schedule": job.schedule,
        "continuous": job.continuous,
        "expectedIntervalMinutes": job.expected_interval_minutes,
        "timeoutSeconds": job.timeout_seconds,
        "status": status,
        "lastRunAt": _iso(last.started_at if last else None),
        "lastRunSucceeded": bool(last.succeeded) if last else None,
        "lastRunDurationSeconds": last.duration_seconds if last else None,
        "lastRunExitCode": last.exit_code if last else None,
        "lastSuccessAt": _iso(last_success_at),
        "minutesSinceLastRun": round(minutes_since) if minutes_since is not None else None,
        "currentRunStartedAt": _iso(guard.get("current_run_started_at")),
        "guardHeartbeatAgeSeconds": guard.get("heartbeat_age_seconds"),
    }


def _run(row: JobRun, *, with_summary: bool = False) -> dict[str, Any]:
    """One executed run, optionally carrying what the job said it did."""
    run: dict[str, Any] = {
        "startedAt": _iso(row.started_at),
        "durationSeconds": row.duration_seconds,
        "succeeded": bool(row.succeeded),
        "exitCode": row.exit_code,
    }
    if with_summary:
        run["finishedAt"] = _iso(row.finished_at)
        # Null, not {}: a run recorded before jobs handed their summaries over,
        # or one killed before it printed, did not say it did nothing -- it did
        # not say. The page has to be able to tell those apart.
        run["summary"] = row.summary if isinstance(row.summary, dict) else None
    return run


def detail(session: Any, name: str) -> dict[str, Any] | None:  # noqa: ANN401 - SQLAlchemy session
    """Return one worker with its full retained run history and summaries.

    None when no such worker is declared, so the route can answer 404 rather
    than an empty page: a mistyped name and a worker that has never run look
    identical otherwise, and only one of them is worth investigating.
    """
    job = next((candidate for candidate in job_catalog.load() if candidate.name == name), None)
    if job is None:
        return None
    now = utcnow()
    rows = list(
        session.execute(
            select(JobRun)
            .where(JobRun.job_name == job.name)
            .order_by(JobRun.started_at.desc(), JobRun.id.desc())
            .limit(job_runs.KEEP_RUNS_PER_JOB)
        ).scalars()
    )
    last_success_at = session.execute(
        select(func.max(JobRun.started_at)).where(JobRun.job_name == job.name, JobRun.succeeded.is_(True))
    ).scalar()
    return {
        "generatedAt": _iso(now),
        "worker": _entry(job, rows[0] if rows else None, last_success_at, now),
        "runs": [_run(row, with_summary=True) for row in rows],
        "retainedRuns": job_runs.KEEP_RUNS_PER_JOB,
        "definitions": _definitions(),
    }


def snapshot(session: Any) -> dict[str, Any]:  # noqa: ANN401 - SQLAlchemy session
    """Return every declared worker with its most recent executed runs."""
    now = utcnow()
    jobs = job_catalog.load()
    names = [job.name for job in jobs]
    latest: dict[str, JobRun] = {}
    history: dict[str, list[JobRun]] = {}
    if names:
        rows = session.execute(
            select(JobRun).where(JobRun.job_name.in_(names)).order_by(JobRun.started_at.desc(), JobRun.id.desc())
        ).scalars()
        for row in rows:
            entries = history.setdefault(row.job_name, [])
            if len(entries) < RECENT_RUNS:
                entries.append(row)
            latest.setdefault(row.job_name, row)
    last_success = dict(
        session.execute(
            select(JobRun.job_name, func.max(JobRun.started_at))
            .where(JobRun.job_name.in_(names or [""]), JobRun.succeeded.is_(True))
            .group_by(JobRun.job_name)
        ).all()
    )

    workers = []
    for job in jobs:
        last = latest.get(job.name)
        workers.append(
            {
                **_entry(job, last, last_success.get(job.name), now),
                "recentRuns": [_run(row) for row in history.get(job.name, ())],
            }
        )
    counts: dict[str, int] = {}
    for worker in workers:
        counts[worker["status"]] = counts.get(worker["status"], 0) + 1
    return {
        "generatedAt": _iso(now),
        "workers": workers,
        "counts": dict(sorted(counts.items())),
        "definitions": _definitions(),
    }
