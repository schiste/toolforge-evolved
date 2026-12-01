# SPDX-License-Identifier: GPL-3.0-or-later
# ruff: noqa: S310, T201 - operator URL reads and annotations are the interface
"""Probe production health and evaluate the documented operational alerts."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DEFAULT_BASE_URL = "https://toolhub-evolved.toolforge.org"
MIN_METRIC_SAMPLE = 100
MAX_5XX_SHARE = 0.01
MAX_P95_SECONDS = 0.5
MAX_CATALOG_AGE_SECONDS = 2 * 60 * 60
# Four live workers, plus room for the pids a few restarts leave behind. The
# baseline file is a cache, so bounding it matters more than remembering a
# process that has not answered a scrape in a long time.
MAX_TRACKED_WORKERS = 16
HTTP_OK = 200
SAMPLE_PATTERN = re.compile(r"^(?P<name>[a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{(?P<labels>.*)\})?\s+(?P<value>\S+)$")
# Both alternatives must not match the same first character: with `[^"]` able to
# match a backslash that `\\.` also starts on, every added `\\!` doubles the ways
# to split the same text, and an unterminated label set backtracks exponentially.
# Excluding the backslash from the negated class makes the split unique.
LABEL_PATTERN = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"')


@dataclass(frozen=True)
class Sample:
    """One numeric Prometheus sample and its bounded labels."""

    name: str
    labels: dict[str, str]
    value: float


@dataclass(frozen=True)
class Alert:
    """One operator-facing threshold violation."""

    code: str
    message: str


def parse_metrics(body: str) -> list[Sample]:
    """Parse the bounded Prometheus text emitted by this service."""
    samples = []
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = SAMPLE_PATTERN.fullmatch(line)
        if match is None:
            raise ValueError(line[:120])
        labels = dict(LABEL_PATTERN.findall(match.group("labels") or ""))
        samples.append(Sample(match.group("name"), labels, float(match.group("value"))))
    return samples


def p95_from_buckets(buckets: dict[str, float], count: float) -> float | None:
    """Read the 95th percentile off a cumulative histogram, or None with no samples."""
    target = count * 0.95
    bounds = sorted(
        (math.inf if raw_bound == "+Inf" else float(raw_bound), cumulative) for raw_bound, cumulative in buckets.items()
    )
    return next((bound for bound, cumulative in bounds if count and cumulative >= target), None)


def _route_counts(entries: object) -> dict[tuple[str, str], int] | None:
    """Index a valid per-route counter breakdown, or return None for malformed state."""
    if not isinstance(entries, list):
        return None
    counts = {}
    for entry in entries:
        if not isinstance(entry, dict):
            return None
        method, route, count = entry.get("method"), entry.get("route"), entry.get("count")
        if (
            not isinstance(method, str)
            or not method
            or not isinstance(route, str)
            or not route
            or isinstance(count, bool)
            or not isinstance(count, int)
            or count < 0
        ):
            return None
        key = (method, route)
        if key in counts:
            return None
        counts[key] = count
    return counts


def _format_route_counts(counts: dict[tuple[str, str], int]) -> list[dict[str, Any]]:
    """Render deterministic route-error rows, largest count first."""
    return [
        {"method": method, "route": route, "count": count}
        for (method, route), count in sorted(counts.items(), key=lambda item: (-item[1], item[0][0], item[0][1]))
        if count > 0
    ]


def summarize_metrics(samples: list[Sample]) -> dict[str, Any]:
    """Reduce one worker scrape to the SLO signals used by alert rules."""
    route_samples = [sample for sample in samples if sample.name == "toolhub_http_requests_total"]
    request_total = int(sum(sample.value for sample in route_samples))
    server_errors = int(sum(sample.value for sample in route_samples if sample.labels.get("status_class") == "5xx"))
    route_error_counts: dict[tuple[str, str], int] = {}
    for sample in route_samples:
        if sample.labels.get("status_class") != "5xx" or sample.value <= 0:
            continue
        key = (sample.labels.get("method", "UNKNOWN"), sample.labels.get("route", "<unknown>"))
        route_error_counts[key] = route_error_counts.get(key, 0) + int(sample.value)
    server_errors_by_route = _format_route_counts(route_error_counts)
    slow_routes = [sample for sample in samples if sample.name == "toolhub_http_requests_over_500ms_total"]
    slow_requests_by_route = (
        _format_route_counts(
            {(sample.labels["method"], sample.labels["route"]): int(sample.value) for sample in slow_routes}
        )
        if slow_routes
        else None
    )
    count = next(
        (sample.value for sample in samples if sample.name == "toolhub_http_request_duration_seconds_count"),
        0.0,
    )
    # Kept as the raw cumulative counts rather than only the percentile they
    # imply: a percentile is not subtractable, so measuring latency over an
    # interval means differencing the buckets and reading p95 off the result.
    buckets = {
        sample.labels.get("le", "+Inf"): sample.value
        for sample in samples
        if sample.name == "toolhub_http_request_duration_seconds_bucket"
    }
    p95 = p95_from_buckets(buckets, count)
    uptime = next(
        (sample.value for sample in samples if sample.name == "toolhub_process_uptime_seconds"),
        None,
    )
    # None on a deployment that predates the info metric; apply_window treats that
    # as an unidentifiable scrape rather than guessing which worker it came from.
    worker = next(
        (sample.labels.get("pid") for sample in samples if sample.name == "toolhub_worker_info"),
        None,
    )
    return {
        "requestTotal": request_total,
        "serverErrorTotal": server_errors,
        "serverErrorsByRoute": server_errors_by_route,
        "serverErrorsByRouteSource": "lifetime",
        "slowRequestsByRoute": slow_requests_by_route,
        "serverErrorShare": server_errors / request_total if request_total else 0.0,
        "p95UpperBoundSeconds": p95,
        "processUptimeSeconds": uptime,
        "workerId": worker,
        "latencyBuckets": buckets,
        "durationCount": count,
    }


def load_window_state(path: Path) -> dict[str, Any]:
    """Read the per-worker baselines, treating anything unreadable as none at all."""
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    workers = state.get("workers") if isinstance(state, dict) else None
    return workers if isinstance(workers, dict) else {}


def save_window_state(path: Path, metrics: dict[str, Any], baselines: dict[str, Any]) -> None:
    """Record this worker's counters alongside the other workers' baselines."""
    worker = metrics.get("workerId")
    if worker is None:
        return
    # Re-inserting at the end keeps the mapping in least-recently-seen order, so
    # truncating from the front evicts retired pids before live ones.
    updated = {key: value for key, value in baselines.items() if key != worker}
    remembered = ("requestTotal", "serverErrorTotal", "processUptimeSeconds", "latencyBuckets", "durationCount")
    updated[worker] = {key: metrics[key] for key in remembered}
    updated[worker]["serverErrorsByRoute"] = metrics.get("serverErrorsByRoute", [])
    updated[worker]["slowRequestsByRoute"] = metrics.get("slowRequestsByRoute")
    kept = dict(list(updated.items())[-MAX_TRACKED_WORKERS:])
    path.write_text(json.dumps({"workers": kept}) + "\n", encoding="utf-8")


def _route_window(
    current: object, previous: object, *, source: str, totals: tuple[int, int] | None = None
) -> tuple[object, str]:
    current_counts = _route_counts(current)
    if current_counts is None or (totals is not None and sum(current_counts.values()) != totals[0]):
        return current, "unavailable" if current is None else "lifetime"
    if source != "interval":
        return current, source
    previous_counts = _route_counts(previous)
    if (
        previous_counts is None
        or (totals is not None and sum(previous_counts.values()) != totals[1])
        or any(current_counts.get(key, 0) < count for key, count in previous_counts.items())
    ):
        return current, "lifetime"
    return _format_route_counts(
        {key: count - previous_counts.get(key, 0) for key, count in current_counts.items()}
    ), source


def apply_window(metrics: dict[str, Any], baselines: dict[str, Any]) -> dict[str, Any]:
    """Narrow the alerting window from the process lifetime to the monitoring interval.

    /metricsz exposes process-lifetime counters, so dividing the current totals
    answers "what share of every request this worker ever served was a 5xx", not
    the interval the alert documents. A worker with 100k clean requests behind it
    can serve hundreds of 5xx in one interval without crossing 1%, and a burst
    during startup keeps paging long after the incident is over. Subtracting the
    previous scrape measures the interval instead.

    Latency has the same two failures for the same reason, so the duration
    histogram is windowed alongside the counters. A percentile cannot be
    subtracted, so it is the cumulative buckets that are differenced and the p95
    that is then read off the interval -- and the minimum-sample guard applies to
    that interval's own count, not to everything the worker has ever served.

    The subtraction is only meaningful within one process. Toolforge runs four
    uWSGI workers, each with its own counters, and a scrape reports whichever one
    answered it -- so baselines are kept per worker. Differencing across two
    workers would invent a ratio out of unrelated totals when they happen to be
    ordered, and look exactly like a restart when they are not: both a missed
    incident and a false page, from the same arithmetic.

    A restart resets the counters, so a scrape whose totals or uptime moved
    backwards is reported whole: those totals *are* the interval since the
    restart. That check stays inside the worker's own baseline, where it also
    covers a reused pid. A worker seen for the first time -- and any scrape from
    a deployment that does not identify its worker -- keeps the lifetime totals
    unchanged, which is the documented behavior for a one-off operator run.
    """
    requests = metrics["requestTotal"]
    errors = metrics["serverErrorTotal"]
    server_errors_by_route = metrics.get("serverErrorsByRoute", [])
    buckets = metrics.get("latencyBuckets") or {}
    samples = metrics.get("durationCount") or 0.0
    previous = baselines.get(metrics.get("workerId"))
    source = "lifetime"
    slow_routes = metrics.get("slowRequestsByRoute")
    route_source = "lifetime"
    slow_source = "unavailable" if slow_routes is None else "lifetime"
    if isinstance(previous, dict):
        prior_requests = previous.get("requestTotal") or 0
        prior_errors = previous.get("serverErrorTotal") or 0
        prior_uptime = previous.get("processUptimeSeconds")
        uptime = metrics["processUptimeSeconds"]
        restarted = (
            prior_requests > requests
            or prior_errors > errors
            or (uptime is not None and prior_uptime is not None and uptime < prior_uptime)
        )
        source = "restart" if restarted else "interval"
        server_errors_by_route, route_source = _route_window(
            server_errors_by_route, previous.get("serverErrorsByRoute"), source=source, totals=(errors, prior_errors)
        )
        slow_routes, slow_source = _route_window(slow_routes, previous.get("slowRequestsByRoute"), source=source)
        if not restarted:
            requests -= prior_requests
            errors -= prior_errors
            prior_buckets = previous.get("latencyBuckets") or {}
            buckets = {bound: value - prior_buckets.get(bound, 0.0) for bound, value in buckets.items()}
            samples -= previous.get("durationCount") or 0.0
    return {
        **metrics,
        "windowServerErrorsByRoute": server_errors_by_route,
        "windowServerErrorsByRouteSource": route_source,
        "windowSlowRequestsByRoute": slow_routes,
        "windowSlowRequestsByRouteSource": slow_source,
        "windowRequestTotal": requests,
        "windowServerErrorTotal": errors,
        "windowServerErrorShare": errors / requests if requests else 0.0,
        "windowSampleTotal": samples,
        "windowP95UpperBoundSeconds": p95_from_buckets(buckets, samples),
        "windowSource": source,
    }


def evaluate(report: dict[str, Any]) -> list[Alert]:
    """Evaluate immediate sentinels and sampled counterparts of documented SLOs."""
    alerts = []
    if not report["probes"]["live"]:
        alerts.append(Alert("liveness", "/livez did not return a healthy response"))
    if not report["probes"]["ready"]:
        alerts.append(Alert("readiness", "/readyz did not return a healthy response"))
    metrics = report["metrics"]
    # Falls back to the lifetime totals so a report that never went through
    # apply_window (an operator run without --state) still evaluates the rule.
    window_requests = metrics.get("windowRequestTotal", metrics["requestTotal"])
    window_share = metrics.get("windowServerErrorShare", metrics["serverErrorShare"])
    if window_requests >= MIN_METRIC_SAMPLE and window_share >= MAX_5XX_SHARE:
        alerts.append(Alert("http-5xx", f"sampled HTTP 5xx share is {window_share:.2%} (limit < 1%)"))
    p95 = metrics.get("windowP95UpperBoundSeconds", metrics["p95UpperBoundSeconds"])
    samples = metrics.get("windowSampleTotal", metrics["requestTotal"])
    if samples >= MIN_METRIC_SAMPLE and p95 is not None and p95 > MAX_P95_SECONDS:
        alerts.append(Alert("http-p95", f"sampled HTTP p95 exceeds {MAX_P95_SECONDS:g}s (bucket {p95:g}s)"))
    age = report["catalog"].get("ageSeconds")
    if age is None or age >= MAX_CATALOG_AGE_SECONDS:
        rendered = "unknown" if age is None else f"{age}s"
        alerts.append(Alert("catalog-age", f"published catalog age is {rendered} (limit < 7200s)"))
    return alerts


def _get(base_url: str, path: str, *, timeout: float) -> tuple[int, str]:
    request = Request(
        f"{base_url.rstrip('/')}{path}",
        headers={"Accept": "application/json,text/plain", "User-Agent": "toolhub-evolved-monitor/1"},
    )
    with urlopen(request, timeout=timeout) as response:
        return response.status, response.read().decode("utf-8", errors="replace")


def _require_ok(status: int) -> None:
    if status != HTTP_OK:
        raise ValueError(str(status))


def collect(base_url: str, *, timeout: float) -> dict[str, Any]:
    """Collect live production probes while retaining partial failure details."""
    report: dict[str, Any] = {
        "checkedAt": datetime.now(tz=UTC).isoformat(timespec="seconds"),
        "baseUrl": base_url,
        "probes": {"live": False, "ready": False},
        "metrics": {
            "requestTotal": 0,
            "serverErrorTotal": 0,
            "serverErrorsByRoute": [],
            "serverErrorsByRouteSource": "unavailable",
            "slowRequestsByRoute": None,
            "serverErrorShare": 0.0,
            "p95UpperBoundSeconds": None,
            "processUptimeSeconds": None,
            "workerId": None,
            "latencyBuckets": {},
            "durationCount": 0.0,
        },
        "catalog": {"ageSeconds": None},
        "collectionErrors": [],
    }
    for name, path in (("live", "/livez"), ("ready", "/readyz")):
        try:
            status, body = _get(base_url, path, timeout=timeout)
            payload = json.loads(body)
            report["probes"][name] = status == HTTP_OK and payload.get("ok") is True
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, OSError) as error:
            report["collectionErrors"].append(f"{path}: {error}")
    try:
        status, body = _get(base_url, "/metricsz", timeout=timeout)
        _require_ok(status)
        report["metrics"] = summarize_metrics(parse_metrics(body))
    except (HTTPError, URLError, TimeoutError, ValueError, OSError) as error:
        report["collectionErrors"].append(f"/metricsz: {error}")
        report["probes"]["ready"] = False
    try:
        status, body = _get(base_url, "/v1/catalog/health/", timeout=timeout)
        payload = json.loads(body)
        _require_ok(status)
        report["catalog"] = {"ageSeconds": payload.get("ageSeconds"), "status": payload.get("status")}
    except (HTTPError, URLError, TimeoutError, ValueError, json.JSONDecodeError, OSError) as error:
        report["collectionErrors"].append(f"/v1/catalog/health/: {error}")
    return report


def exercise_alerts() -> list[Alert]:
    """Evaluate every rule against one deterministic synthetic incident."""
    report = {
        "probes": {"live": False, "ready": False},
        "metrics": {
            "requestTotal": 100,
            "serverErrorTotal": 2,
            "serverErrorShare": 0.02,
            "p95UpperBoundSeconds": 1.0,
        },
        "catalog": {"ageSeconds": MAX_CATALOG_AGE_SECONDS},
    }
    return evaluate(report)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--state", type=Path, help="baseline file used to measure the interval between runs")
    parser.add_argument("--exercise-alerts", action="store_true")
    args = parser.parse_args(argv)
    if args.exercise_alerts:
        alerts = exercise_alerts()
        expected = {"liveness", "readiness", "http-5xx", "http-p95", "catalog-age"}
        detected = {alert.code for alert in alerts}
        for alert in alerts:
            print(f"::notice title=Exercised {alert.code}::{alert.message}")
        return 0 if detected == expected else 1

    report = collect(args.base_url, timeout=args.timeout)
    scraped = not any(error.startswith("/metricsz:") for error in report["collectionErrors"])
    if args.state and scraped:
        baselines = load_window_state(args.state)
        report["metrics"] = apply_window(report["metrics"], baselines)
        # Written before evaluating so a paging run still advances the baseline;
        # a failed scrape is skipped entirely, because saving its zeroed defaults
        # would make the next interval look like the counters had jumped.
        save_window_state(args.state, report["metrics"], baselines)
    alerts = evaluate(report)
    report["alerts"] = [asdict(alert) for alert in alerts]
    rendered = json.dumps(report, indent=2, sort_keys=True)
    print(rendered)
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    for error in report["collectionErrors"]:
        print(f"::error title=Monitoring collection failed::{error}", file=sys.stderr)
    for alert in alerts:
        print(f"::error title={alert.code}::{alert.message}", file=sys.stderr)
    return 1 if report["collectionErrors"] or alerts else 0


if __name__ == "__main__":  # pragma: no cover - operator entry point
    raise SystemExit(main())
