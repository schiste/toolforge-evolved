# SPDX-License-Identifier: GPL-3.0-or-later
"""Report workers that have stopped reporting, because nothing else can.

`workers.snapshot` already classifies every declared job against its own
schedule, and `_status` calls a stalled worker the state that "must be
impossible to miss". It was missed anyway: the classification was only ever
rendered on /workers, so noticing it required a human to open the page.

The gap it leaves is not theoretical, and not rare. Three times now a job has
died on every single tick while every automatic surface reported nothing:

* `catalog-validation`, from 2026-08-25 19:06, OOM-killed for a day.
* `inference-enrichment`, from 2026-08-27 13:41, OOM-killed for 16 hours.
* `crawler`, from 2026-08-03, breaker-tripped for ten days.

Each was invisible for the same reason. A job dies in one of three ways that
produce no failure mail: SIGKILL, which skips `job_guard.sh`'s exit trap so no
run is ever recorded; the guard's overlap skip, which exits 0 by design; and
the guard's breaker, which also exits 0. `emails: onfailure` fires on a
non-zero exit, and none of those three produce one. The job's own silence is
the only evidence that exists, so something has to read it on a schedule.

That is all this module does: read the classification that already exists and
turn it into a non-zero exit, which is the one signal Toolforge will mail.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from backend import workers
from backend.models import JobRun, utcnow

if TYPE_CHECKING:
    from collections.abc import Sequence

#: States that wake someone. `late` is included deliberately even though
#: schedules slip for ordinary reasons; an interrupted lock and a disabled
#: breaker also need attention before their run history alone becomes stale.
ALARMING = (
    workers.STATUS_DISABLED,
    workers.STATUS_INTERRUPTED,
    workers.STATUS_STALLED,
    workers.STATUS_FAILING,
    workers.STATUS_LATE,
)

#: Reported in the summary but never alarmed on. `unknown` means the job has
#: never recorded a run at all, which reads identically for a job deployed
#: minutes ago, a job on a freshly restored database, and a job that has been
#: broken since birth. Alarming on it would fire for all 32 jobs at once after
#: a restore. The honest cost is stated rather than hidden: a job that has
#: never once succeeded stays quiet here, and only /workers will show it.
QUIET = (workers.STATUS_UNKNOWN,)
ALERT_REMINDER_SECONDS = 24 * 60 * 60


def _signature(entries: object) -> tuple[tuple[str, str], ...] | None:
    """Stable identity for the active alert set, or None for old summaries."""
    if not isinstance(entries, list):
        return None
    return tuple(
        sorted(
            (entry["name"], entry["status"])
            for entry in entries
            if isinstance(entry, dict) and isinstance(entry.get("name"), str) and isinstance(entry.get("status"), str)
        )
    )


def _iso(value: datetime | None) -> str:
    return value.isoformat(timespec="seconds") + "Z" if value else ""


def _parse_utc(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except (ValueError, OverflowError, OSError):
        return None
    if parsed.tzinfo is None:
        return parsed
    try:
        return parsed.astimezone(UTC).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
        return None


def _entry(worker: dict[str, Any]) -> dict[str, Any]:
    """Reduce one worker to what a failure mail needs to act on it."""
    return {
        "name": worker["name"],
        "status": worker["status"],
        "lastRunAt": worker["lastRunAt"],
        "lastSuccessAt": worker["lastSuccessAt"],
        "minutesSinceLastRun": worker["minutesSinceLastRun"],
        "expectedIntervalMinutes": worker["expectedIntervalMinutes"],
        "lastRunExitCode": worker["lastRunExitCode"],
        "currentRunStartedAt": worker["currentRunStartedAt"],
        "guardHeartbeatAgeSeconds": worker["guardHeartbeatAgeSeconds"],
    }


def _by_status(entries: Sequence[dict[str, Any]], status: str) -> list[str]:
    return sorted(entry["name"] for entry in entries if entry["status"] == status)


def check(session: Any) -> dict[str, Any]:  # noqa: ANN401 - SQLAlchemy session
    """Classify every declared worker and say which ones warrant a mail.

    Returns the summary this job prints. `alarming` is what the caller turns
    into an exit code; everything else is there so the mail explains itself
    without needing the page open.
    """
    snapshot = workers.snapshot(session)
    all_workers = snapshot["workers"]
    alarming = [_entry(worker) for worker in all_workers if worker["status"] in ALARMING]
    quiet = [_entry(worker) for worker in all_workers if worker["status"] in QUIET]
    previous = session.execute(
        select(JobRun.summary)
        .where(JobRun.job_name == "job-watchdog")
        .order_by(JobRun.started_at.desc(), JobRun.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    now = utcnow()
    previous_signature = _signature(previous.get("alarming")) if isinstance(previous, dict) else None
    current_signature = _signature(alarming)
    last_notified_at = _parse_utc(previous.get("lastNotifiedAt")) if isinstance(previous, dict) else None
    signature_changed = previous_signature is None or current_signature != previous_signature
    reminder_due = last_notified_at is None or (now - last_notified_at).total_seconds() >= ALERT_REMINDER_SECONDS
    notification_required = bool(alarming) and (signature_changed or reminder_due)
    if notification_required:
        last_notified_at = now
    elif not alarming:
        last_notified_at = None
    return {
        "checked": len(all_workers),
        "counts": snapshot["counts"],
        "alarming": sorted(alarming, key=lambda entry: (entry["status"], entry["name"])),
        # Named rather than counted: the whole point is that these are the
        # jobs no automatic signal will ever mention again.
        "neverRan": sorted(entry["name"] for entry in quiet),
        "stalled": _by_status(alarming, workers.STATUS_STALLED),
        "failing": _by_status(alarming, workers.STATUS_FAILING),
        "late": _by_status(alarming, workers.STATUS_LATE),
        "interrupted": _by_status(alarming, workers.STATUS_INTERRUPTED),
        "disabled": _by_status(alarming, workers.STATUS_DISABLED),
        "notificationRequired": notification_required,
        "lastNotifiedAt": _iso(last_notified_at),
    }
