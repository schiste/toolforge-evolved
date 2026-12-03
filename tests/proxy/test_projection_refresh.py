# SPDX-License-Identifier: GPL-3.0-or-later
"""Regression coverage for the last-good projection orchestration."""

import contextlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "proxy"))

import projection_refresh  # noqa: E402
from backend import db  # noqa: E402
from backend.models import ApiCacheMeta  # noqa: E402


@pytest.fixture(autouse=True)
def database():
    db.configure("sqlite://")
    db.init_schema()


def test_refresh_reuses_fresh_inputs_then_publishes_and_precomputes(monkeypatch):
    order = []
    plan = {"toolhubAccounts": False, "toolforgeAccounts": True, "catalog": False}
    monkeypatch.setattr(projection_refresh, "_sync_plan", lambda *_args, **_kwargs: plan)
    monkeypatch.setattr(
        projection_refresh,
        "_parallel_sync",
        lambda actual: order.append(("sync", actual)) or {"toolforgeAccounts": {"status": "idle"}},
    )
    monkeypatch.setattr(
        projection_refresh.people_reconcile,
        "drain_queue",
        lambda **_kwargs: order.append("retire") or {"processed": 0},
    )
    monkeypatch.setattr(projection_refresh, "_identity_fingerprint", lambda: "fingerprint")
    monkeypatch.setattr(projection_refresh, "_identity_is_current", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(
        projection_refresh,
        "_publish_identity_projection",
        lambda fingerprint, **_kwargs: order.append(("publish", fingerprint)) or {"published": True},
    )
    monkeypatch.setattr(
        projection_refresh.catalog_statistics,
        "snapshot",
        lambda **_kwargs: (
            order.append("statistics") or {"generatedAt": "2026-08-13T00:00:00Z", "catalog": {"totalTools": 4473}}
        ),
    )
    monkeypatch.setattr(
        projection_refresh.catalog_coverage,
        "refresh",
        lambda: order.append("coverage") or {"stored": True, "generatedAt": "2026-08-13T00:00:00Z", "tools": 4473},
    )

    report = projection_refresh.run(max_age_seconds=123)

    assert report["status"] == "completed"
    assert report["failurePhase"] is None
    # Coverage reads the projections the publish stage just wrote, so it has to
    # run after them -- and after statistics, which is the same whole-catalog
    # pass this job exists to keep off the request path.
    assert order == [("sync", plan), "retire", ("publish", "fingerprint"), "statistics", "coverage"]
    assert report["stages"]["parallelSync"]["plan"] == plan
    assert report["stages"]["statistics"]["metrics"]["totalTools"] == 4473
    assert report["stages"]["coverage"]["metrics"]["tools"] == 4473
    with db.session_scope() as session:
        persisted = session.get(ApiCacheMeta, projection_refresh.RUN_META_KEY)
        assert persisted is not None
        assert '"status":"completed"' in persisted.value


def test_refresh_persists_failure_phase_without_publishing(monkeypatch):
    monkeypatch.setattr(
        projection_refresh,
        "_sync_plan",
        lambda *_args, **_kwargs: {"toolhubAccounts": True, "toolforgeAccounts": True, "catalog": True},
    )
    monkeypatch.setattr(
        projection_refresh,
        "_parallel_sync",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("upstream unavailable")),
    )

    with pytest.raises(RuntimeError, match="upstream unavailable"):
        projection_refresh.run()

    with db.session_scope() as session:
        persisted = session.get(ApiCacheMeta, projection_refresh.RUN_META_KEY)
        assert persisted is not None
        assert '"failurePhase":"parallel-sync"' in persisted.value
        assert '"status":"failed"' in persisted.value


def test_refresh_persists_input_lock_overlap_as_a_healthy_defer(monkeypatch):
    monkeypatch.setattr(
        projection_refresh,
        "_sync_plan",
        lambda *_args, **_kwargs: {"toolhubAccounts": True, "toolforgeAccounts": True, "catalog": False},
    )
    monkeypatch.setattr(
        projection_refresh,
        "_parallel_sync",
        lambda *_args: (_ for _ in ()).throw(
            projection_refresh.ProjectionRefreshDeferredError(
                "projection already refreshing: toolforgeAccounts, toolhubAccounts"
            )
        ),
    )

    report = projection_refresh.run()

    assert report["status"] == "deferred"
    assert report["failurePhase"] is None
    assert report["reason"] == "projection already refreshing: toolforgeAccounts, toolhubAccounts"
    with db.session_scope() as session:
        persisted = session.get(ApiCacheMeta, projection_refresh.RUN_META_KEY)
        assert persisted is not None
        assert '"status":"deferred"' in persisted.value


def test_parallel_refresh_uses_incremental_catalog_sync(monkeypatch):
    monkeypatch.setattr(
        projection_refresh.catalog_sync,
        "run",
        lambda: {"phase": "steady", "completed": True},
    )
    monkeypatch.setattr(
        projection_refresh.catalog_sync,
        "run_complete",
        lambda **_kwargs: pytest.fail("normal projection refresh must not download a complete catalog"),
    )

    result = projection_refresh._parallel_sync(  # noqa: SLF001 - orchestration contract
        {"toolhubAccounts": False, "toolforgeAccounts": False, "catalog": True}
    )

    assert result["catalog"]["phase"] == "steady"
    assert result["catalog"]["cacheHit"] is False


def test_parallel_refresh_releases_account_locks_before_catalog_sync(monkeypatch):
    completed = set()
    monkeypatch.setattr(
        projection_refresh.account_sync,
        "run_complete",
        lambda: completed.add("toolhubAccounts") or {"status": "idle"},
    )
    monkeypatch.setattr(
        projection_refresh.toolforge_account_sync,
        "run",
        lambda: completed.add("toolforgeAccounts") or {"status": "idle"},
    )

    def catalog():
        assert completed == {"toolhubAccounts", "toolforgeAccounts"}
        return {"phase": "steady", "completed": True}

    monkeypatch.setattr(projection_refresh, "_run_catalog_sync", catalog)

    result = projection_refresh._parallel_sync(  # noqa: SLF001 - orchestration contract
        {"toolhubAccounts": True, "toolforgeAccounts": True, "catalog": True}
    )

    assert set(result) == {"toolhubAccounts", "toolforgeAccounts", "catalog"}


def test_parallel_refresh_defers_when_scheduled_catalog_worker_owns_lock(monkeypatch):
    lock_names = []

    class BusyLock:
        def __enter__(self):
            return False

        def __exit__(self, *_args):
            return None

    monkeypatch.setattr(
        projection_refresh.db,
        "advisory_lock",
        lambda name: lock_names.append(name) or BusyLock(),
    )
    monkeypatch.setattr(
        projection_refresh.catalog_sync,
        "run",
        lambda: pytest.fail("contended projection refresh must not start a second catalog writer"),
    )

    with pytest.raises(projection_refresh.ProjectionRefreshDeferredError, match="catalog"):
        projection_refresh._parallel_sync(  # noqa: SLF001 - orchestration contract
            {"toolhubAccounts": False, "toolforgeAccounts": False, "catalog": True}
        )

    assert lock_names == ["toolhub-evolved:catalog-sync"]


def test_job_contract_has_bounded_full_audit_and_retires_old_schedules():
    jobs = (ROOT / "jobs.yaml").read_text(encoding="utf-8")
    deploy = (ROOT / "tools" / "deploy.sh").read_text(encoding="utf-8")

    assert "name: projection-refresh" in jobs
    assert "name: catalog-integrity" in jobs
    # Twice monthly, on whatever minute keeps it clear of the hourly jobs:
    # it shared :17 with crawler and job-watchdog, and the connection grant is
    # measured at the busiest minute rather than the typical one.
    assert 'schedule: "44 3 1,15 * *"' in jobs
    assert "catalog_sync.py --complete" in jobs
    assert "name: source-attestations-full" in jobs
    assert "timeout: 900" in jobs
    assert "retired_job in account-sync toolforge-account-sync catalog-snapshot" in deploy
    assert "webservice restart" in deploy
    assert "Restart command returned" in deploy
    assert "deployment-diagnostics.jsonl" in deploy
    assert 'deployment_log_dir="$HOME/deployment-logs"' in deploy
    assert "projection-refresh-$deploy_run_id.out" in deploy
    assert 'ln -sfn "$projection_out" "$HOME/projection-refresh-deploy.out"' in deploy


def test_identity_publication_does_not_repeat_network_candidate_discovery(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        projection_refresh.people_reconcile,
        "run",
        lambda _session, **kwargs: captured.update(kwargs) or {"sourceAttestations": {}},
    )
    monkeypatch.setattr(projection_refresh.db, "advisory_lock", lambda *_args, **_kwargs: AcquiredLock())

    with db.session_scope() as session:
        session.add(ApiCacheMeta(key=projection_refresh.IDENTITY_META_KEY, value="old"))
    result = projection_refresh._publish_identity_projection(
        "new",
        changed_since=projection_refresh.EARLIEST_IDENTITY_CHANGE,
    )

    assert result["published"] is True
    assert captured["discover_candidates"] is False


def test_full_source_audit_uses_concurrency_safe_batched_runner(monkeypatch):
    order = []
    monkeypatch.setattr(
        projection_refresh,
        "_sync_plan",
        lambda *_args, **_kwargs: {"toolhubAccounts": False, "toolforgeAccounts": False, "catalog": False},
    )
    monkeypatch.setattr(
        projection_refresh,
        "_parallel_sync",
        lambda *_args: {},
    )
    monkeypatch.setattr(projection_refresh.people_reconcile, "drain_queue", lambda **_kwargs: {})
    monkeypatch.setattr(projection_refresh, "_identity_fingerprint", lambda: "current")
    monkeypatch.setattr(projection_refresh, "_identity_is_current", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(
        projection_refresh.source_attestations,
        "refresh_full_batched",
        lambda: order.append("source-audit") or {"fullAudit": 1, "batches": 12},
    )
    monkeypatch.setattr(
        projection_refresh.catalog_statistics,
        "snapshot",
        lambda **_kwargs: (
            order.append("statistics") or {"generatedAt": "2026-08-14T00:00:00Z", "catalog": {"totalTools": 2}}
        ),
    )
    monkeypatch.setattr(
        projection_refresh.catalog_coverage,
        "refresh",
        lambda: order.append("coverage") or {"stored": True, "generatedAt": "2026-08-14T00:00:00Z", "tools": 2},
    )

    report = projection_refresh.run(full_sources=True)

    assert order == ["source-audit", "statistics", "coverage"]
    assert report["stages"]["fullSourceAudit"]["metrics"]["batches"] == 12


class AcquiredLock:
    def __enter__(self):
        return True

    def __exit__(self, *_args):
        return False


def test_retiring_people_takes_the_lock_every_other_person_writer_respects(monkeypatch):
    """The gap that made the reconcile job fail on a schedule move.

    `drain_queue` writes the same tables the identity projection does, and was
    the one person-writing stage here that took no lock. For its duration
    `people-identity-reconcile` saw the lock free, began its own pass, and the
    two met on InnoDB row locks -- which no cron placement could fix, because
    every deploy queues this job at an arbitrary minute.
    """
    held = []

    @contextlib.contextmanager
    def _record(name, **kwargs):
        held.append(name)
        yield True

    monkeypatch.setattr(projection_refresh.db, "advisory_lock", _record)
    monkeypatch.setattr(projection_refresh.people_reconcile, "drain_queue", lambda **_: {"processed": 0, "claimed": 0})

    assert projection_refresh._drain_canonical_retirements() == {"processed": 0, "claimed": 0}
    assert held == ["toolhub-evolved:people-reconcile"]


def test_retiring_people_skips_rather_than_racing_when_the_lock_is_held(monkeypatch):
    """The queue is a backlog: what this pass skips is still queued."""
    drained = []

    @contextlib.contextmanager
    def _denied(name, **kwargs):
        yield False

    monkeypatch.setattr(projection_refresh.db, "advisory_lock", _denied)
    monkeypatch.setattr(projection_refresh.people_reconcile, "drain_queue", lambda **_: drained.append(1) or {})

    assert projection_refresh._drain_canonical_retirements()["status"] == "locked"
    assert drained == [], "a denied lock must not fall through to the write"


def test_projection_refresh_does_not_publish_partial_catalog(monkeypatch, tmp_path):
    handoff = tmp_path / "summary.json"
    monkeypatch.setenv("TOOLHUB_JOB_SUMMARY_FILE", str(handoff))
    monkeypatch.setattr(projection_refresh.job_runner, "configure", lambda **_kwargs: None)
    monkeypatch.setattr(
        projection_refresh,
        "_sync_plan",
        lambda *_args, **_kwargs: {"toolhubAccounts": False, "toolforgeAccounts": False, "catalog": True},
    )
    monkeypatch.setattr(
        projection_refresh,
        "_run_catalog_sync",
        lambda: {"phase": "backfill", "completed": False},
    )
    monkeypatch.setattr(
        projection_refresh, "_identity_fingerprint", lambda: pytest.fail("partial inputs cannot publish")
    )

    assert projection_refresh.main([]) == projection_refresh.job_contract.EXIT_SKIPPED

    with db.session_scope() as session:
        persisted = session.get(ApiCacheMeta, projection_refresh.RUN_META_KEY)
        assert '"status":"deferred"' in persisted.value
        assert session.get(ApiCacheMeta, projection_refresh.IDENTITY_META_KEY) is None


def test_projection_failure_hands_off_phase_without_internal_exception_text(monkeypatch, tmp_path):
    handoff = tmp_path / "summary.json"
    monkeypatch.setenv("TOOLHUB_JOB_SUMMARY_FILE", str(handoff))
    monkeypatch.setattr(
        projection_refresh,
        "_sync_plan",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("internal detail")),
    )
    with pytest.raises(RuntimeError, match="internal detail"):
        projection_refresh.run()

    assert json.loads(handoff.read_text()) == {
        "status": "failed",
        "failurePhase": "parallel-sync",
        "failureCategory": "unexpected",
    }


@pytest.mark.parametrize(("fail_on", "phase"), [(1, "setup"), (2, "persist-report")])
def test_refresh_reports_persistence_failures(monkeypatch, tmp_path, fail_on, phase):
    handoff = tmp_path / "summary.json"
    monkeypatch.setenv("TOOLHUB_JOB_SUMMARY_FILE", str(handoff))
    original = RuntimeError("internal persistence detail")
    attempts = 0

    def persist(_report):
        nonlocal attempts
        attempts += 1
        if attempts >= fail_on:
            raise original

    def wait_for_input(_plan):
        raise projection_refresh.ProjectionRefreshDeferredError("catalog not ready")

    monkeypatch.setattr(projection_refresh, "_persist", persist)
    monkeypatch.setattr(projection_refresh, "_parallel_sync", wait_for_input)
    with pytest.raises(RuntimeError) as raised:
        projection_refresh.run()

    assert raised.value is original
    assert json.loads(handoff.read_text()) == {
        "status": "failed",
        "failurePhase": phase,
        "failureCategory": "unexpected",
    }


def test_projection_refresh_defers_a_contended_identity_writer(monkeypatch):
    @contextlib.contextmanager
    def denied(name):
        assert name == "toolhub-evolved:people-reconcile"
        yield False

    monkeypatch.setattr(projection_refresh.db, "advisory_lock", denied)
    monkeypatch.setattr(projection_refresh, "_parallel_sync", lambda _plan: {})
    monkeypatch.setattr(projection_refresh, "_drain_canonical_retirements", lambda: {})
    monkeypatch.setattr(projection_refresh, "_identity_fingerprint", lambda: "new")
    monkeypatch.setattr(projection_refresh.catalog_statistics, "snapshot", lambda **_: pytest.fail("deferred"))

    report = projection_refresh.run()
    assert report["status"] == "deferred"
    assert report["reason"] == "identity publication already running"
    with db.session_scope() as session:
        assert session.get(ApiCacheMeta, projection_refresh.IDENTITY_META_KEY) is None
