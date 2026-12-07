# SPDX-License-Identifier: GPL-3.0-or-later
"""Refresh last-good public projections outside the code deployment path."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import account_sync
import catalog_sync
import toolforge_account_sync
from backend import (
    catalog_coverage,
    catalog_statistics,
    db,
    identity_graph,
    job_contract,
    job_runner,
    people_policy,
    people_reconcile,
    projection_policy,
    source_attestations,
)
from backend.models import (
    ApiCacheMeta,
    ToolCatalogSyncState,
    ToolforgeAccountSyncState,
    ToolhubAccountSyncState,
    utcnow,
)

if TYPE_CHECKING:
    from collections.abc import Callable

RUN_META_KEY = "projection_refresh_last_run"
IDENTITY_META_KEY = "identity_projection_input_v2"
IDENTITY_RULES_VERSION = projection_policy.module_fingerprint(
    identity_graph,
    people_policy,
    people_reconcile,
    source_attestations,
    namespace="identity-publication-policy-v1",
)
DEFAULT_MAX_AGE_SECONDS = 21_600
# The two account generations can run side by side, and each one holds an
# advisory lock while its own session works underneath it. That makes this a
# connection budget as much as a thread count: the pool is sized from this same
# number in main(), so raising it here without raising it there would starve the
# threads it adds -- and raising it at all spends connections the account does
# not have.
#
# One, therefore, and the syncs run in turn. At two this job cost four
# connections where every other job costs two, which put the account at exactly
# its 20-connection limit whenever this ran beside the once-a-minute jobs; the
# deploy on 2026-09-02 returned a 500 from that overlap while this job was
# refreshing. This runs every six hours and the generations are network-bound,
# so serializing them costs wall-clock nobody is waiting on. The executor stays
# because the width is a budget decision rather than a structural one: if the
# account grows, this number is the only thing that has to change.
PARALLEL_SYNC_WORKERS = 1
EARLIEST_IDENTITY_CHANGE = datetime(1970, 1, 1)  # noqa: DTZ001 - database timestamps are intentionally naive UTC


class ProjectionRefreshDeferredError(RuntimeError):
    """Raised when a required input or the identity writer is not ready."""


def _iso(value: Any) -> str | None:  # noqa: ANN401 - datetime helper
    return value.isoformat(timespec="seconds") + "Z" if value is not None else None


def _persist(payload: dict[str, Any]) -> None:
    with db.session_scope() as session:
        row = session.get(ApiCacheMeta, RUN_META_KEY)
        if row is None:
            row = ApiCacheMeta(key=RUN_META_KEY, value="")
            session.add(row)
        row.value = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        row.updated_at = utcnow()


def _fresh(completed_at: Any, cutoff: Any, status: str | None) -> bool:  # noqa: ANN401
    return completed_at is not None and completed_at >= cutoff and status == "idle"


def _sync_plan(max_age_seconds: int, *, force: bool) -> dict[str, bool]:
    if force:
        return {"toolhubAccounts": True, "toolforgeAccounts": True, "catalog": True}
    cutoff = utcnow() - timedelta(seconds=max(0, max_age_seconds))
    with db.session_scope() as session:
        toolhub = session.get(ToolhubAccountSyncState, account_sync.STATE_KEY)
        toolforge = session.get(ToolforgeAccountSyncState, toolforge_account_sync.STATE_KEY)
        catalog = session.get(ToolCatalogSyncState, catalog_sync.STATE_KEY)
        return {
            "toolhubAccounts": not (toolhub and _fresh(toolhub.last_completed_at, cutoff, toolhub.status)),
            "toolforgeAccounts": not (toolforge and _fresh(toolforge.last_completed_at, cutoff, toolforge.status)),
            "catalog": not (catalog and _fresh(catalog.last_completed_at, cutoff, catalog.status)),
        }


def _run_catalog_sync() -> dict[str, Any]:
    """Share the catalog writer lock with scheduled sync and integrity jobs."""
    with db.advisory_lock("toolhub-evolved:catalog-sync") as acquired:
        if not acquired:
            return {"status": "locked", "completed": False}
        return catalog_sync.run()


def _parallel_sync(plan: dict[str, bool]) -> dict[str, dict[str, Any]]:
    tasks: dict[str, Callable[[], dict[str, Any]]] = {
        "toolhubAccounts": account_sync.run_complete,
        "toolforgeAccounts": toolforge_account_sync.run,
    }
    results: dict[str, dict[str, Any]] = {
        name: {"status": "fresh", "cacheHit": True} for name, should_run in plan.items() if not should_run
    }
    with ThreadPoolExecutor(max_workers=PARALLEL_SYNC_WORKERS, thread_name_prefix="projection-sync") as executor:
        futures = {executor.submit(task): name for name, task in tasks.items() if plan.get(name)}
        for future in as_completed(futures):
            name = futures[future]
            results[name] = {**future.result(), "cacheHit": False}
    if plan.get("catalog"):
        # Account generations retain advisory-lock connections while they
        # synchronize. Start the catalog writer after those locks are released
        # so the bounded MariaDB pool still has capacity for its transactions.
        # This remains incremental; scheduled integrity owns routine snapshots.
        results["catalog"] = {**_run_catalog_sync(), "cacheHit": False}
    locked = [name for name, result in results.items() if result.get("status") == "locked"]
    if locked:
        raise ProjectionRefreshDeferredError("projection already refreshing: " + ", ".join(sorted(locked)))
    if results.get("catalog", {}).get("completed") is False:
        reason = "catalog backfill has not completed"
        raise ProjectionRefreshDeferredError(reason)
    return results


def _identity_fingerprint() -> str:
    with db.session_scope() as session:
        return f"{IDENTITY_RULES_VERSION}:{identity_graph.input_fingerprint(session)}"


def _identity_marker() -> ApiCacheMeta | None:
    with db.session_scope() as session:
        return session.get(ApiCacheMeta, IDENTITY_META_KEY)


def _identity_is_current(fingerprint: str, *, force: bool) -> bool:
    if force:
        return False
    with db.session_scope() as session:
        row = session.get(ApiCacheMeta, IDENTITY_META_KEY)
        return row is not None and row.value == fingerprint


def _drain_canonical_retirements() -> dict[str, Any]:
    """Retire queued people under the lock every other person writer respects.

    `drain_queue` writes the same tables `_publish_identity_projection` does,
    and was the one person-writing stage in this file that took no lock -- so
    for its duration `people-identity-reconcile` saw the lock free, started its
    own pass, and the two met on InnoDB row locks instead. Short (measured at
    3-5ms) is not the same as safe: the window is small, and this job is
    started by every deploy as well as by cron, so it lands at arbitrary
    minutes and no schedule can be placed around it.

    Skips rather than waits, because the queue is a backlog: whatever this pass
    would have retired is still queued for the holder, or for the next run.
    """
    with db.advisory_lock("toolhub-evolved:people-reconcile") as acquired:
        if not acquired:
            return {"status": "locked", "processed": 0}
        return people_reconcile.drain_queue(reason="canonical_retired")


def _publish_identity_projection(fingerprint: str, *, changed_since: datetime) -> dict[str, Any]:
    with db.advisory_lock("toolhub-evolved:people-reconcile") as acquired:
        if not acquired:
            reason = "identity publication already running"
            raise ProjectionRefreshDeferredError(reason)
        with db.session_scope() as session:
            people = people_reconcile.run(
                session,
                mode=people_reconcile.MODE_APPLY,
                # Network-backed unresolved-label discovery has its own hourly
                # bounded job. Projection publication uses stable local inputs
                # only, keeping this transaction deterministic and short.
                discover_candidates=False,
                candidate_label_limit=people_reconcile.DEFAULT_CANDIDATE_LABEL_LIMIT,
                rebuild_tools=False,
                sync_accounts=True,
                refresh_sources=True,
                source_changes_since=changed_since,
            )
            marker = session.get(ApiCacheMeta, IDENTITY_META_KEY)
            if marker is None:
                marker = ApiCacheMeta(key=IDENTITY_META_KEY, value=fingerprint)
                session.add(marker)
            else:
                marker.value = fingerprint
                marker.updated_at = utcnow()
    return {"status": "published", "published": True, "people": people}


def _timed(call: Callable[[], Any]) -> tuple[Any, int]:
    started = time.monotonic()
    return call(), round((time.monotonic() - started) * 1000)


def run(  # noqa: PLR0915 - orchestration stages are reported separately
    *, force: bool = False, full_sources: bool = False, max_age_seconds: int = DEFAULT_MAX_AGE_SECONDS
) -> dict[str, Any]:
    """Refresh inputs concurrently, then atomically publish one derived graph."""
    started_at = utcnow()
    report: dict[str, Any] = {
        "status": "running",
        "startedAt": _iso(started_at),
        "failurePhase": "setup",
        "stages": {},
    }
    try:
        _persist(report)
        report["failurePhase"] = "parallel-sync"
        plan = _sync_plan(max_age_seconds, force=force)
        sync, duration = _timed(lambda: _parallel_sync(plan))
        report["stages"]["parallelSync"] = {"durationMs": duration, "plan": plan, "results": sync}
        _persist(report)

        report["failurePhase"] = "canonical-retirements"
        retirements, duration = _timed(_drain_canonical_retirements)
        report["stages"]["retirements"] = {"durationMs": duration, "metrics": retirements}

        report["failurePhase"] = "identity-publication"
        fingerprint = _identity_fingerprint()
        identity_marker = _identity_marker()
        changed_since = identity_marker.updated_at if identity_marker is not None else EARLIEST_IDENTITY_CHANGE
        if _identity_is_current(fingerprint, force=force):
            identity: dict[str, Any] = {"status": "fresh", "published": False, "cacheHit": True}
            duration = 0
        else:
            identity, duration = _timed(lambda: _publish_identity_projection(fingerprint, changed_since=changed_since))
            identity["cacheHit"] = False
        report["stages"]["identityProjection"] = {"durationMs": duration, "metrics": identity}

        if full_sources:
            report["failurePhase"] = "full-source-audit"
            sources, duration = _timed(source_attestations.refresh_full_batched)
            report["stages"]["fullSourceAudit"] = {"durationMs": duration, "metrics": sources}

        report["failurePhase"] = "statistics"
        statistics, duration = _timed(lambda: catalog_statistics.snapshot(force=True))
        report["stages"]["statistics"] = {
            "durationMs": duration,
            "metrics": {"generatedAt": statistics["generatedAt"], "totalTools": statistics["catalog"]["totalTools"]},
        }
        # Coverage reads the projections this run just rewrote. Rebuilding it
        # here, rather than leaving it to the first request that finds the cached
        # copy stale, keeps the whole-catalog provenance pass off the request
        # path -- the same trade the statistics snapshot above makes.
        report["failurePhase"] = "coverage"
        coverage, duration = _timed(catalog_coverage.refresh)
        report["stages"]["coverage"] = {"durationMs": duration, "metrics": coverage}

        report["status"] = "completed"
        report["failurePhase"] = None
    except ProjectionRefreshDeferredError as error:
        # An input or writer is still in progress. Preserve the reason for
        # operators and let the next pass use the completed generation.
        report["status"] = "deferred"
        report["failurePhase"] = None
        report["reason"] = str(error)[:2000]
    except Exception as error:
        report.update(job_runner.publish_failure("projection-refresh", report["failurePhase"], error))
        raise
    finally:
        report["completedAt"] = _iso(utcnow())
        report["durationMs"] = round((utcnow() - started_at).total_seconds() * 1000)
        if report["status"] == "failed":
            # The diagnostic write can hit the same outage as the original
            # stage. Do not replace that stage's traceback with a second one.
            with contextlib.suppress(Exception):
                _persist(report)
        else:
            try:
                _persist(report)
            except Exception as error:
                job_runner.publish_failure("projection-refresh", "persist-report", error)
                raise
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="ignore projection freshness")
    parser.add_argument("--full-sources", action="store_true", help="run the periodic complete source audit")
    parser.add_argument(
        "--max-age-seconds",
        type=int,
        default=int(os.environ.get("PROJECTION_MAX_AGE_SECONDS", DEFAULT_MAX_AGE_SECONDS)),
    )
    args = parser.parse_args(argv)
    # Its own phases take advisory locks -- catalog-sync and people-reconcile --
    # so it is a locking job even though it does not go through run_job.
    job_runner.configure(concurrency=PARALLEL_SYNC_WORKERS, takes_lock=True)
    report = run(force=args.force, full_sources=args.full_sources, max_age_seconds=args.max_age_seconds)
    sys.stdout.write("projection-refresh: " + json.dumps(report, sort_keys=True) + "\n")
    # Only the guard interprets exit 75 as an ordinary overlap, not Toolforge
    # itself; direct and deploy-triggered jobs keep their existing contract.
    if report["status"] == "deferred" and os.environ.get("TOOLHUB_JOB_SUMMARY_FILE"):
        return job_contract.EXIT_SKIPPED
    return job_contract.EXIT_OK


if __name__ == "__main__":  # pragma: no cover - operator entrypoint
    raise SystemExit(main())
