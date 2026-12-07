# SPDX-License-Identifier: GPL-3.0-or-later
"""The watchdog turns a worker's silence into the one signal Toolforge mails."""

import json
import os
import re
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "proxy"))

import job_watchdog as job  # noqa: E402
from backend import db, job_watchdog as watchdog, workers  # noqa: E402
from backend.models import JobRun, utcnow  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db(monkeypatch, tmp_path):
    monkeypatch.setenv("TOOLHUB_DB_URL", "sqlite://")
    monkeypatch.setenv("TOOLHUB_JOB_GUARD_DIR", str(tmp_path / "guard"))
    db.configure("sqlite://")
    db.init_schema()


def _run(session, job_name, *, minutes_ago, succeeded=True, exit_code=0):
    started = datetime.now(tz=UTC).replace(tzinfo=None) - timedelta(minutes=minutes_ago)
    session.add(
        JobRun(
            job_name=job_name,
            started_at=started,
            finished_at=started + timedelta(seconds=3),
            duration_seconds=3,
            exit_code=exit_code,
            succeeded=succeeded,
        )
    )


def _check_with(*runs):
    with db.session_scope() as session:
        for kwargs in runs:
            _run(session, **kwargs)
        session.flush()
        return watchdog.check(session)


def test_a_recently_successful_worker_raises_nothing():
    report = _check_with({"job_name": "crawler", "minutes_ago": 5})
    assert "crawler" not in {entry["name"] for entry in report["alarming"]}


def test_a_worker_silent_for_ten_periods_is_alarming():
    # The condition that went unnoticed three times: every tick killed, so
    # nothing was ever recorded and no exit code ever reached anyone.
    report = _check_with({"job_name": "crawler", "minutes_ago": 10 * 24 * 60})
    assert "crawler" in report["stalled"]
    assert "crawler" in {entry["name"] for entry in report["alarming"]}


def test_a_failed_last_run_is_alarming():
    report = _check_with({"job_name": "crawler", "minutes_ago": 1, "succeeded": False, "exit_code": 7})
    assert "crawler" in report["failing"]


def test_a_worker_merely_running_behind_is_alarming_too():
    """`late` is in the alarm set by choice, so a slip is reported, not filtered."""
    hourly = next(job for job in _catalog() if job.expected_interval_minutes == 60 and not job.continuous)
    report = _check_with({"job_name": hourly.name, "minutes_ago": 60 * workers.LATE_PERIODS + 5})
    assert hourly.name in report["late"]


def test_notification_timestamp_parser_accepts_utc_and_rejects_bad_values():
    assert watchdog._parse_utc("2026-12-04T18:00:00Z") == datetime(2026, 12, 4, 18)
    assert watchdog._parse_utc("2026-12-04T18:00:00") == datetime(2026, 12, 4, 18)
    assert watchdog._parse_utc(None) is None
    assert watchdog._parse_utc("") is None
    assert watchdog._parse_utc("not-a-timestamp") is None
    assert watchdog._parse_utc("0001-01-01T00:00:00+23:59") is None


def test_alarm_signature_rejects_legacy_and_filters_malformed_entries():
    assert watchdog._signature(None) is None
    assert watchdog._signature([None, {}, {"name": 7, "status": "late"}, {"name": "crawler", "status": None}]) == ()


def test_an_interrupted_guard_run_alarms_before_a_database_run_would_be_late():
    guard_dir = Path(os.environ["TOOLHUB_JOB_GUARD_DIR"])
    lock_dir = guard_dir / ".toolinfo-source-index.lock"
    lock_dir.mkdir(parents=True)
    (guard_dir / ".toolinfo-source-index.run").write_text(str(int(time.time()) - 8 * 60))
    stale_at = time.time() - workers.GUARD_STALE_AFTER_SECONDS
    os.utime(lock_dir, (stale_at, stale_at))

    report = _check_with({"job_name": "toolinfo-source-index", "minutes_ago": 60})

    assert "toolinfo-source-index" in report["interrupted"]
    alert = next(item for item in report["alarming"] if item["name"] == "toolinfo-source-index")
    assert alert["currentRunStartedAt"]
    assert alert["guardHeartbeatAgeSeconds"] >= workers.GUARD_STALE_AFTER_SECONDS


def test_a_guard_disabled_worker_alarms_even_without_a_recent_run_record():
    guard_dir = Path(os.environ["TOOLHUB_JOB_GUARD_DIR"])
    guard_dir.mkdir()
    (guard_dir / "toolinfo-source-index.state").write_text("failure_streak=3\ndisabled=1\n")

    report = _check_with()

    assert "toolinfo-source-index" in report["disabled"]


def test_the_same_alarm_is_not_emailed_every_hour():
    _check_with({"job_name": "crawler", "minutes_ago": 10 * 24 * 60})
    with db.session_scope() as session:
        first = watchdog.check(session)
    assert first["notificationRequired"] is True

    now = utcnow()
    job.job_runs.record(job.JOB_NAME, now - timedelta(seconds=1), now, 0, summary=first)
    with db.session_scope() as session:
        repeated = watchdog.check(session)

    assert repeated["alarming"]
    assert repeated["notificationRequired"] is False
    assert repeated["lastNotifiedAt"] == first["lastNotifiedAt"]


def test_a_daily_reminder_is_emailed_again():
    _check_with({"job_name": "crawler", "minutes_ago": 10 * 24 * 60})
    with db.session_scope() as session:
        first = watchdog.check(session)
    old = utcnow() - timedelta(days=2)
    old_summary = {**first, "lastNotifiedAt": old.isoformat(timespec="seconds") + "Z"}
    job.job_runs.record(job.JOB_NAME, old - timedelta(seconds=1), old, 0, summary=old_summary)

    with db.session_scope() as session:
        reminder = watchdog.check(session)

    assert reminder["notificationRequired"] is True


def test_a_changed_alarm_set_is_emailed_again():
    _check_with({"job_name": "crawler", "minutes_ago": 10 * 24 * 60})
    with db.session_scope() as session:
        first = watchdog.check(session)
    now = utcnow()
    job.job_runs.record(job.JOB_NAME, now - timedelta(seconds=1), now, 0, summary=first)

    with db.session_scope() as session:
        _run(session, "people-reconcile", minutes_ago=22 * 24 * 60)
        session.flush()
        changed = watchdog.check(session)

    assert changed["notificationRequired"] is True
    assert {entry["name"] for entry in changed["alarming"]} >= {"crawler", "people-reconcile"}


def test_a_suppressed_alert_exits_successfully_without_another_email(monkeypatch, capsys):
    monkeypatch.setattr(
        watchdog,
        "check",
        lambda _session: {
            "checked": 1,
            "alarming": [{"name": "crawler", "status": "late"}],
            "neverRan": [],
            "notificationRequired": False,
        },
    )

    assert job.main() == 0
    assert capsys.readouterr().err == ""


def _catalog():
    from backend import job_catalog

    return job_catalog.load()


def test_a_worker_that_never_ran_is_named_but_never_alarms():
    """The deliberate hole, pinned so it cannot close by accident.

    `unknown` reads the same for a job deployed a minute ago, one on a restored
    database, and one broken since birth. Alarming on it would mail about every
    declared job at once after a restore, so it is reported and nothing more.
    """
    report = _check_with({"job_name": "crawler", "minutes_ago": 5})
    assert report["neverRan"], "a fresh database should leave most jobs never-run"
    assert "crawler" not in report["neverRan"]
    never_ran = set(report["neverRan"])
    alarming = {entry["name"] for entry in report["alarming"]}
    assert never_ran & alarming == set()


def test_the_summary_carries_enough_to_act_without_opening_the_page():
    report = _check_with({"job_name": "crawler", "minutes_ago": 10 * 24 * 60})
    entry = next(item for item in report["alarming"] if item["name"] == "crawler")
    assert entry["lastRunAt"]
    assert entry["expectedIntervalMinutes"] > 0
    assert entry["minutesSinceLastRun"] >= 10 * 24 * 60


def test_a_quiet_fleet_exits_zero_and_a_stalled_one_does_not(monkeypatch, capsys):
    """The exit code is the whole alarm: Toolforge mails on that and nothing else."""
    monkeypatch.setattr(watchdog, "check", lambda _session: {"checked": 3, "alarming": [], "neverRan": []})
    assert job.main() == 0
    quiet = capsys.readouterr()
    assert quiet.err == "", "a healthy fleet must not cry wolf"
    assert json.loads(quiet.out.strip().removeprefix("job-watchdog: "))["checked"] == 3

    monkeypatch.setattr(
        watchdog,
        "check",
        lambda _session: {"checked": 3, "alarming": [{"name": "crawler", "status": "stalled"}], "neverRan": []},
    )
    assert job.main() != 0
    captured = capsys.readouterr()
    assert "crawler" in captured.err
    printed = json.loads(captured.out.strip().removeprefix("job-watchdog: "))
    assert printed["checked"] == 3


def test_the_watchdog_records_its_own_run(monkeypatch):
    monkeypatch.setattr(watchdog, "check", lambda _session: {"checked": 1, "alarming": [], "neverRan": []})
    job.main()
    with db.session_scope() as session:
        assert session.query(JobRun).filter(JobRun.job_name == job.JOB_NAME).count() == 1


def test_its_own_run_is_recorded_as_healthy_even_while_it_is_alarming(monkeypatch):
    """The verdict is about other jobs; recording it here would hide this one's death."""
    monkeypatch.setattr(
        watchdog,
        "check",
        lambda _session: {"checked": 1, "alarming": [{"name": "crawler", "status": "stalled"}], "neverRan": []},
    )
    assert job.main() != 0
    with db.session_scope() as session:
        recorded = session.query(JobRun).filter(JobRun.job_name == job.JOB_NAME).one()
    assert recorded.succeeded is True


def test_a_recorder_failure_does_not_swallow_the_alarm(monkeypatch, capsys):
    """Observability must never turn a real alarm into a silent success."""
    monkeypatch.setattr(
        watchdog,
        "check",
        lambda _session: {"checked": 1, "alarming": [{"name": "crawler", "status": "stalled"}], "neverRan": []},
    )
    monkeypatch.setattr(job.job_runs, "record", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("db gone")))
    assert job.main() != 0
    assert "could not record run" in capsys.readouterr().err


def test_the_watchdog_is_not_wrapped_in_the_circuit_breaker():
    """A watchdog behind a breaker is not a watchdog.

    job_guard.sh disables a job after three consecutive non-zero exits, and
    this job exits non-zero exactly when something else is wrong. Wrapping it
    would let any stall lasting three ticks silence its own alarm -- the same
    way the crawler's breaker retired it for ten days in 2026-08.
    """
    block = _jobs_yaml_block("job-watchdog")
    command = next(line for line in block if line.strip().startswith("command:"))
    assert "job_guard.sh" not in command, "the watchdog must not run under the circuit breaker"
    assert "emails: onfailure" in "\n".join(block), "without this the non-zero exit reaches nobody"


def _jobs_yaml_block(name):
    lines = (ROOT / "jobs.yaml").read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if re.fullmatch(rf"- name:\s+{re.escape(name)}", line.strip()))
    block = [lines[start]]
    for line in lines[start + 1 :]:
        if line.strip().startswith("- name:"):
            break
        block.append(line)
    return block


def test_the_watchdog_is_declared_and_therefore_watches_itself():
    """It appears in its own catalogue, so its own silence is at least visible."""
    assert job.JOB_NAME in {declared.name for declared in _catalog()}
