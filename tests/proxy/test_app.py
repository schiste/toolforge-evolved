"""Behaviour + security tests for the Toolforge proxy (proxy/app.py).

Covers the reverse-proxy contract (read-only, no-follow-redirects, size cap,
cache-only-on-success, transparent status relay), the static-file traversal
guard, and the baseline security headers. The CSP test recomputes the inline
theme-script hash from index.html and asserts the proxy's CSP carries it, so the
hash can never silently drift out of sync.
"""

import base64
import gzip
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "proxy"))

# app.py calls backend.register() at import time, which refuses to start without
# a session secret. Supply one before the import rather than weakening the guard.
os.environ.setdefault("TOOLHUB_SECRET_KEY", "test-secret")

import app as proxy_app  # noqa: E402  (path injected above)
from backend import db  # noqa: E402
from backend.models import ApiCache, CanonicalToolCache, PersonReconciliationQueue  # noqa: E402


@pytest.fixture(autouse=True)
def _clear_cache(monkeypatch):
    """The proxy's API cache and read limiter are process-wide; isolate tests."""
    proxy_app.api_cache.clear()
    proxy_app.security.clear_rate_limits()
    monkeypatch.setattr(proxy_app.api_cache, "maybe_poll_recent_changes", lambda *_args, **_kwargs: 0)
    yield
    proxy_app.api_cache.clear()
    proxy_app.security.clear_rate_limits()


@pytest.fixture
def client():
    proxy_app.app.config["TESTING"] = True
    proxy_app.app.config["TRUSTED_HOSTS"] = [
        *proxy_app.backend.LOCAL_TRUSTED_HOSTS,
        *proxy_app.backend.DEFAULT_TRUSTED_HOSTS,
    ]
    return proxy_app.app.test_client()


class FakeUpstream:
    """Minimal stand-in for a streamed `requests` response."""

    def __init__(self, status_code, body=b"{}", content_type="application/json", headers=None, json_payload=None):
        self.status_code = status_code
        self._body = body
        self._json_payload = json_payload
        self.headers = {"content-type": content_type, **(headers or {})}
        self.closed = False

    @property
    def ok(self):
        return self.status_code < 400

    def iter_content(self, chunk_size):
        for i in range(0, len(self._body), chunk_size):
            yield self._body[i : i + chunk_size]

    def close(self):
        self.closed = True

    def json(self):
        if isinstance(self._json_payload, ValueError):
            raise self._json_payload
        return self._json_payload


@pytest.fixture
def fake_get(monkeypatch):
    """Stub the pooled session's `.get`; return a dict capturing args + call count."""
    captured = {"calls": 0}

    def install(response=None, *, raises=None):
        def _get(url, **kwargs):
            captured["calls"] += 1
            captured["url"] = url
            captured["kwargs"] = kwargs
            if raises is not None:
                raise raises
            return response

        monkeypatch.setattr(proxy_app._SESSION, "get", _get)
        return captured

    return install


@pytest.fixture
def fake_background_get(monkeypatch):
    """Stub the background refresh session's `.get`; return captured args + call count."""
    captured = {"calls": 0}

    def install(response=None, *, raises=None):
        def _get(url, **kwargs):
            captured["calls"] += 1
            captured["url"] = url
            captured["kwargs"] = kwargs
            if raises is not None:
                raise raises
            return response

        monkeypatch.setattr(proxy_app._BACKGROUND_SESSION, "get", _get)
        return captured

    return install


@pytest.fixture
def scheduled_revalidations(monkeypatch):
    """Capture background revalidation scheduling without running a thread."""
    scheduled = []
    monkeypatch.setattr(
        proxy_app, "_schedule_background_revalidation", lambda url, stale: scheduled.append((url, stale))
    )
    return scheduled


# ---- security headers ------------------------------------------------------


def test_baseline_security_headers(client):
    resp = client.get("/")
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert "max-age=" in resp.headers["Strict-Transport-Security"]
    assert "geolocation=()" in resp.headers["Permissions-Policy"]


def test_csp_is_strict_and_matches_inline_script(client):
    html = (ROOT / "public_html" / "index.html").read_text(encoding="utf-8")
    inline = re.findall(r"<script>([\s\S]*?)</script>", html)
    assert len(inline) == 1, "index.html must have exactly one inline <script> (the CSP carries one hash)"
    digest = base64.b64encode(hashlib.sha256(inline[0].encode("utf-8")).digest()).decode()

    csp = client.get("/").headers["Content-Security-Policy"]
    script_src = next(d for d in csp.split(";") if d.strip().startswith("script-src"))
    assert f"sha256-{digest}" in script_src, "CSP script-src hash is stale vs the index.html inline script"
    assert "'unsafe-inline'" not in script_src, "script-src must stay strict (no unsafe-inline)"
    assert "worker-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "object-src 'none'" in csp


# ---- reverse proxy ---------------------------------------------------------

LEGACY_REQUEST_TIME_UPSTREAM = pytest.mark.skip(
    reason="request-time upstream proxy removed; synchronizer tests own I/O"
)


def test_non_get_is_rejected_read_only(client):
    resp = client.post("/api/tools/")
    assert resp.status_code == 405
    assert resp.get_json()["error"] == "read-only proxy"


def test_parent_directory_segments_are_rejected(client):
    # Flask decodes %2f before routing, so this reaches the view as "../../o/token/"
    # and would otherwise be normalized by requests into a fetch outside /api/.
    for path in ("..%2f..%2fo%2ftoken%2f", "../admin/", "tools/../../admin/"):
        resp = client.get(f"/api/{path}")
        assert resp.status_code == 400, path
        assert resp.get_json()["error"] == "invalid api path"


def test_catalog_cache_miss_never_contacts_upstream(client):
    response = client.get("/api/tools/not-persisted/")
    assert response.status_code == 503
    assert response.get_json()["error"] == "local replica entry unavailable"
    assert response.headers["X-Toolhub-Evolved-Upstream"] == "none"


def test_legacy_health_serves_liveness_without_the_cache(client, monkeypatch):
    def fail(_url):
        raise AssertionError("liveness should not consult the replica")

    monkeypatch.setattr(proxy_app.api_cache, "get", fail)
    for path in ("/api/health", "/api/health/"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.get_json() == {"ok": True, "status": "alive"}


@pytest.mark.parametrize(
    ("legacy", "local"),
    [
        ("/api/", "/v1/catalog/"),
        ("/api/search/tools/?q=mcp&page_size=1", "/v1/catalog/search/tools/?q=mcp&page_size=1"),
        (
            "/api/search/tools/?q=https://example.test/a%23b&format=json",
            "/v1/catalog/search/tools/?q=https://example.test/a%23b&format=json",
        ),
        ("/api/tools/?format=json", "/v1/catalog/search/tools/?format=json"),
        ("/api/lists/?featured=true", "/v1/catalog/lists/?featured=true"),
        ("/api/recent/", "/v1/catalog/recent/"),
    ],
)
def test_legacy_catalog_cache_miss_redirects_to_local_reads(client, legacy, local):
    response = client.get(legacy)
    assert response.status_code == 307
    assert response.headers["Location"] == local


def test_legacy_schema_redirects_to_the_local_catalog_contract(client):
    response = client.get("/api/schema/?format=openapi")
    assert response.status_code == 308
    assert response.headers["Location"] == "/v1/catalog/schema/"


def test_catalog_compatibility_route_serves_expired_local_row(client):
    proxy_app.api_cache.put_success(
        "https://toolhub.wikimedia.org/api/crawler/runs/",
        proxy_app.api_cache.CacheableResponse(
            status=200,
            content_type="application/json",
            body=b'{"results":[]}',
        ),
        fresh_seconds=-1,
        stale_if_error_seconds=0,
    )
    response = client.get("/api/crawler/runs/")
    assert response.status_code == 200
    assert response.get_json() == {"results": []}
    assert response.headers["X-Toolhub-Evolved-Cache"] == "replica"
    assert response.headers["X-Toolhub-Evolved-Upstream"] == "none"


@LEGACY_REQUEST_TIME_UPSTREAM
def test_anonymous_reads_are_rate_limited(client, fake_get, monkeypatch):
    fake_get(FakeUpstream(200, b"{}"))
    clock = {"t": 100.0}
    monkeypatch.setattr(proxy_app.security.time, "monotonic", lambda: clock["t"])
    for _ in range(proxy_app.security.READ_LIMIT):
        assert client.get("/api/tools/x/").status_code == 200
    resp = client.get("/api/tools/x/")
    assert resp.status_code == 429
    assert resp.headers["Retry-After"]
    clock["t"] += proxy_app.security.WRITE_WINDOW_SECONDS + 1  # window rolls over
    assert client.get("/api/tools/x/").status_code == 200


@LEGACY_REQUEST_TIME_UPSTREAM
def test_upstream_exception_returns_502(client, fake_get):
    fake_get(raises=proxy_app.requests.RequestException("boom"))
    resp = client.get("/api/tools/")
    assert resp.status_code == 502
    assert resp.get_json()["error"] == "upstream unavailable"
    assert resp.headers["Cache-Control"] == "no-store"
    assert resp.headers["X-Toolhub-Evolved-Cache"] == "miss"
    assert resp.headers["X-Toolhub-Evolved-Upstream"] == "timeout"


@LEGACY_REQUEST_TIME_UPSTREAM
def test_success_is_relayed_and_cached(client, fake_get):
    captured = fake_get(FakeUpstream(200, b'{"ok":true}'))
    resp = client.get("/api/search/tools/?q=wiki&page=2")
    assert resp.status_code == 200
    assert resp.data == b'{"ok":true}'
    search_ttl = proxy_app.api_cache.SEARCH_FRESH_SECONDS
    assert resp.headers["Cache-Control"] == f"public, max-age={search_ttl}, stale-if-error=86400"
    # query string forwarded verbatim, and redirects must not be followed
    assert captured["url"] == "https://toolhub.wikimedia.org/api/search/tools/?q=wiki&page=2"
    assert captured["kwargs"]["allow_redirects"] is False
    assert captured["kwargs"]["timeout"] == 20
    assert resp.headers["X-Toolhub-Evolved-Cache"] == "miss"
    assert resp.headers["X-Toolhub-Evolved-Upstream"] == "200"
    timing = resp.headers["Server-Timing"]
    assert 'cache;desc="miss"' in timing
    assert re.search(r'upstream;dur=\d+\.\d;desc="200"', timing)
    assert re.search(r"app;dur=\d+\.\d", timing)
    with db.session_scope() as s:
        row = s.query(ApiCache).one()
        assert row.url == captured["url"]
        assert row.status == 200
        assert row.body == b'{"ok":true}'


@LEGACY_REQUEST_TIME_UPSTREAM
def test_successful_tool_payload_populates_canonical_tool_cache(client, fake_get):
    body = b'{"results":[{"name":"toolforge-demo","title":"Demo","description":"Cached canonical tool"}]}'
    fake_get(FakeUpstream(200, body))

    resp = client.get("/api/search/tools/?q=demo")

    assert resp.status_code == 200
    with db.session_scope() as s:
        row = s.get(CanonicalToolCache, "toolforge-demo")
        assert row is not None
        assert row.record["title"] == "Demo"
        assert row.source_url == "https://toolhub.wikimedia.org/api/search/tools/?q=demo"
        queue = s.get(PersonReconciliationQueue, "toolforge-demo")
        assert queue is not None
        assert queue.reason == "canonical_fetch"


@LEGACY_REQUEST_TIME_UPSTREAM
def test_successful_list_detail_payload_populates_canonical_tool_cache(client, fake_get):
    body = b'{"id":"L1","tools":[{"name":"listed-tool","title":"Listed","description":"From a list"}]}'
    fake_get(FakeUpstream(200, body))

    resp = client.get("/api/lists/L1/")

    assert resp.status_code == 200
    with db.session_scope() as s:
        row = s.get(CanonicalToolCache, "listed-tool")
        assert row is not None
        assert row.record["title"] == "Listed"
        assert row.source_url == "https://toolhub.wikimedia.org/api/lists/L1/"


@LEGACY_REQUEST_TIME_UPSTREAM
def test_error_status_is_relayed_but_not_cached(client, fake_get):
    fake_get(FakeUpstream(503, b'{"error":"upstream"}'))
    resp = client.get("/api/tools/")
    assert resp.status_code == 503
    assert resp.headers["Cache-Control"] == "no-store"
    assert resp.headers["X-Toolhub-Evolved-Cache"] == "miss"
    assert resp.headers["X-Toolhub-Evolved-Upstream"] == "503"


@LEGACY_REQUEST_TIME_UPSTREAM
def test_redirect_is_relayed_not_followed(client, fake_get):
    captured = fake_get(FakeUpstream(302, b"", content_type="text/html"))
    resp = client.get("/api/whatever/")
    assert resp.status_code == 302
    assert captured["kwargs"]["allow_redirects"] is False
    assert resp.headers["Cache-Control"] == "no-store"
    assert resp.headers["X-Toolhub-Evolved-Cache"] == "miss"
    assert resp.headers["X-Toolhub-Evolved-Upstream"] == "302"


@LEGACY_REQUEST_TIME_UPSTREAM
def test_oversize_response_is_rejected(client, fake_get, monkeypatch):
    monkeypatch.setattr(proxy_app, "_MAX_UPSTREAM_BYTES", 8)
    upstream = FakeUpstream(200, b"x" * 64)
    fake_get(upstream)
    resp = client.get("/api/tools/")
    assert resp.status_code == 502
    assert resp.get_json()["error"] == "upstream response too large"
    assert resp.headers["Cache-Control"] == "no-store"
    assert resp.headers["X-Toolhub-Evolved-Cache"] == "miss"
    assert resp.headers["X-Toolhub-Evolved-Upstream"] == "200"
    assert upstream.closed is True, "the oversized stream must be closed"


@LEGACY_REQUEST_TIME_UPSTREAM
def test_repeated_get_is_served_from_the_ttl_cache(client, fake_get):
    captured = fake_get(FakeUpstream(200, b'{"v":1}'))
    first = client.get("/api/ui/home/")
    second = client.get("/api/ui/home/")
    assert captured["calls"] == 1, "second identical GET must hit the persistent API cache"
    assert first.data == second.data == b'{"v":1}'
    default_ttl = proxy_app.api_cache.DEFAULT_FRESH_SECONDS
    assert second.headers["Cache-Control"] == f"public, max-age={default_ttl}, stale-if-error=86400"
    assert second.headers["X-Toolhub-Evolved-Cache"] == "hit"
    assert second.headers["X-Toolhub-Evolved-Upstream"] == "200"
    timing = second.headers["Server-Timing"]
    assert 'cache;desc="hit"' in timing
    assert 'upstream;desc="200"' in timing
    assert re.search(r"app;dur=\d+\.\d", timing)


def test_cache_policy_uses_endpoint_specific_ttls():
    """Pin the freshness windows. These are deliberately long: the
    api-cache-invalidator evicts what actually changed, so a short window
    only adds upstream revalidations. Changing a number here should be a
    conscious retune, not a side effect."""
    assert proxy_app.api_cache.policy_for_url("https://toolhub.wikimedia.org/api/recent/").fresh_seconds == 5 * 60
    assert (
        proxy_app.api_cache.policy_for_url("https://toolhub.wikimedia.org/api/search/tools/?q=wiki").fresh_seconds
        == 30 * 60
    )
    assert (
        proxy_app.api_cache.policy_for_url("https://toolhub.wikimedia.org/api/tools/citoid/").fresh_seconds
        == 6 * 60 * 60
    )
    assert (
        proxy_app.api_cache.policy_for_url("https://toolhub.wikimedia.org/api/lists/123/").fresh_seconds == 6 * 60 * 60
    )
    assert proxy_app.api_cache.policy_for_url("https://toolhub.wikimedia.org/api/schema/").fresh_seconds == 86400


@LEGACY_REQUEST_TIME_UPSTREAM
def test_detail_cache_stores_stale_if_error_after_fresh_window(client, fake_get, monkeypatch):
    clock = {"t": datetime(2026, 1, 1, 12, 0, 0)}
    monkeypatch.setattr(proxy_app.api_cache, "utcnow", lambda: clock["t"])
    fake_get(FakeUpstream(200, b'{"name":"citoid"}'))
    resp = client.get("/api/tools/citoid/")
    detail_ttl = proxy_app.api_cache.DETAIL_FRESH_SECONDS
    assert resp.headers["Cache-Control"] == f"public, max-age={detail_ttl}, stale-if-error=86400"
    with db.session_scope() as s:
        row = s.query(ApiCache).one()
        assert row.expires_at == clock["t"] + timedelta(seconds=detail_ttl)
        assert row.stale_until == clock["t"] + timedelta(seconds=detail_ttl + 86400)


@LEGACY_REQUEST_TIME_UPSTREAM
def test_stale_cache_is_served_immediately_after_ttl(client, fake_get, monkeypatch, scheduled_revalidations):
    clock = {"t": datetime(2026, 1, 1, 12, 0, 0)}
    monkeypatch.setattr(proxy_app.api_cache, "utcnow", lambda: clock["t"])
    captured = fake_get(FakeUpstream(200, b'{"v":1}'))
    client.get("/api/tools/")
    assert captured["calls"] == 1
    clock["t"] += timedelta(seconds=proxy_app.api_cache.FRESH_SECONDS + 1)  # past the fresh window
    resp = client.get("/api/tools/")
    assert captured["calls"] == 1, "stale cache must not wait for upstream"
    assert resp.status_code == 200
    assert resp.data == b'{"v":1}'
    assert resp.headers["X-Toolhub-Evolved-Cache"] == "stale"
    assert resp.headers["X-Toolhub-Evolved-Upstream"] == "background"
    assert 'cache;desc="stale"' in resp.headers["Server-Timing"]
    assert 'upstream;desc="background"' in resp.headers["Server-Timing"]
    assert "Response is stale" in resp.headers["Warning"]
    assert len(scheduled_revalidations) == 1
    assert scheduled_revalidations[0][0] == "https://toolhub.wikimedia.org/api/tools/"
    assert scheduled_revalidations[0][1].stale is True


@LEGACY_REQUEST_TIME_UPSTREAM
def test_background_revalidation_is_scheduled_once_and_refreshes_the_row(
    client, fake_get, fake_background_get, monkeypatch
):
    clock = {"t": datetime(2026, 1, 1, 12, 0, 0)}
    monkeypatch.setattr(proxy_app.api_cache, "utcnow", lambda: clock["t"])
    fake_get(FakeUpstream(200, b'{"v":1}'))
    client.get("/api/tools/")
    clock["t"] += timedelta(seconds=proxy_app.api_cache.FRESH_SECONDS + 1)

    ran = []
    monkeypatch.setattr(proxy_app._BACKGROUND_REFRESH, "submit", lambda fn, *a: ran.append((fn, a)))
    client.get("/api/tools/")
    client.get("/api/tools/")  # already in flight → not queued twice
    assert len(ran) == 1

    background = fake_background_get(FakeUpstream(200, b'{"v":2}'))
    ran[0][0](*ran[0][1])  # run what the pool would have run
    assert background["calls"] == 1
    assert proxy_app._BACKGROUND_REFRESHING == set(), "in-flight marker must be cleared"
    assert client.get("/api/tools/").data == b'{"v":2}'


@LEGACY_REQUEST_TIME_UPSTREAM
def test_background_revalidation_swallows_failures(client, fake_get, fake_background_get, monkeypatch):
    clock = {"t": datetime(2026, 1, 1, 12, 0, 0)}
    monkeypatch.setattr(proxy_app.api_cache, "utcnow", lambda: clock["t"])
    fake_get(FakeUpstream(200, b'{"v":1}'))
    client.get("/api/tools/")
    clock["t"] += timedelta(seconds=proxy_app.api_cache.FRESH_SECONDS + 1)
    stale = proxy_app.api_cache.get("https://toolhub.wikimedia.org/api/tools/", allow_stale=True)

    # An unreachable upstream returns early; anything else is caught. Either way the
    # served response must be unaffected and the in-flight marker released.
    fake_background_get(raises=proxy_app.requests.RequestException("boom"))
    proxy_app._background_revalidate("https://toolhub.wikimedia.org/api/tools/", stale)
    monkeypatch.setattr(proxy_app, "_fetch_upstream", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("kaboom")))
    proxy_app._background_revalidate("https://toolhub.wikimedia.org/api/tools/", stale)
    assert proxy_app._BACKGROUND_REFRESHING == set()
    assert client.get("/api/tools/").data == b'{"v":1}'


@LEGACY_REQUEST_TIME_UPSTREAM
def test_background_revalidation_keeps_the_stale_row_on_a_transient_upstream_status(
    client, fake_get, fake_background_get, monkeypatch
):
    clock = {"t": datetime(2026, 1, 1, 12, 0, 0)}
    monkeypatch.setattr(proxy_app.api_cache, "utcnow", lambda: clock["t"])
    fake_get(FakeUpstream(200, b'{"v":1}'))
    client.get("/api/tools/")
    clock["t"] += timedelta(seconds=proxy_app.api_cache.FRESH_SECONDS + 1)
    stale = proxy_app.api_cache.get("https://toolhub.wikimedia.org/api/tools/", allow_stale=True)

    # Serving stale happens in the request path now, so the relay only sees a
    # non-None stale row during a background refresh. A 503 there must not
    # overwrite the good body we are still serving.
    fake_background_get(FakeUpstream(503, b'{"error":"down"}'))
    proxy_app._background_revalidate("https://toolhub.wikimedia.org/api/tools/", stale)
    assert client.get("/api/tools/").data == b'{"v":1}'


def test_server_timing_helpers_handle_empty_and_untimed_requests(client):
    resp = proxy_app.Response("{}")
    proxy_app._append_server_timing(resp)  # nothing to add → header untouched
    assert "Server-Timing" not in resp.headers
    # A response built outside the request lifecycle has no recorded start time.
    with proxy_app.app.test_request_context("/"):
        out = proxy_app.set_security_headers(proxy_app.Response("{}"))
    assert "app;dur=" not in out.headers.get("Server-Timing", "")


@LEGACY_REQUEST_TIME_UPSTREAM
def test_error_response_is_not_cached(client, fake_get):
    captured = fake_get(FakeUpstream(503, b'{"error":"x"}'))
    client.get("/api/tools/")
    client.get("/api/tools/")
    assert captured["calls"] == 2, "a 5xx must not be cached — every call re-fetches"


@LEGACY_REQUEST_TIME_UPSTREAM
def test_cache_miss_does_not_poll_recent_changes_on_request_path(client, fake_get, monkeypatch):
    captured = fake_get(FakeUpstream(200, b'{"ok":true}'))

    def fail_if_polled(_fetch_recent):
        raise AssertionError("recent-change polling belongs to the scheduled job")

    monkeypatch.setattr(proxy_app.api_cache, "maybe_poll_recent_changes", fail_if_polled)
    resp = client.get("/api/tools/no-cache-yet/")
    assert resp.status_code == 200
    assert captured["calls"] == 1
    assert resp.headers["X-Toolhub-Evolved-Cache"] == "miss"


@pytest.mark.parametrize(
    ("path", "private_row"),
    [
        ("/api/recent/?page_size=30", {"content_type": "favorite", "content_id": "private-tool"}),
        (
            "/api/auditlogs/?page_size=25",
            {"action": "favorite-removed", "target": {"type": "favorite", "id": "private-tool"}},
        ),
    ],
)
@LEGACY_REQUEST_TIME_UPSTREAM
def test_public_activity_proxy_filters_private_preferences_on_miss_and_hit(client, fake_get, path, private_row):
    public_row = {"content_type": "tool", "content_id": "public-tool"}
    body = json.dumps({"count": 2, "results": [private_row, public_row]}).encode()
    captured = fake_get(FakeUpstream(200, body))

    first = client.get(path)
    second = client.get(path)

    assert first.get_json()["results"] == [public_row]
    assert second.get_json()["results"] == [public_row]
    assert captured["calls"] == 1


@LEGACY_REQUEST_TIME_UPSTREAM
def test_stale_cache_does_not_block_on_upstream_exception(client, fake_get, monkeypatch, scheduled_revalidations):
    clock = {"t": datetime(2026, 1, 1, 12, 0, 0)}
    monkeypatch.setattr(proxy_app.api_cache, "utcnow", lambda: clock["t"])
    captured = fake_get(FakeUpstream(200, b'{"v":1}'))
    client.get("/api/tools/")
    clock["t"] += timedelta(seconds=proxy_app.api_cache.FRESH_SECONDS + 1)
    calls_before_stale = captured["calls"]

    stale_captured = fake_get(raises=proxy_app.requests.RequestException("timeout"))
    resp = client.get("/api/tools/")
    assert captured["calls"] == calls_before_stale
    assert stale_captured["calls"] == calls_before_stale
    assert resp.status_code == 200
    assert resp.data == b'{"v":1}'
    assert resp.headers["X-Toolhub-Evolved-Cache"] == "stale"
    assert resp.headers["X-Toolhub-Evolved-Upstream"] == "background"
    assert "Response is stale" in resp.headers["Warning"]
    assert len(scheduled_revalidations) == 1


@LEGACY_REQUEST_TIME_UPSTREAM
def test_stale_cache_does_not_block_on_transient_upstream_status(
    client, fake_get, monkeypatch, scheduled_revalidations
):
    clock = {"t": datetime(2026, 1, 1, 12, 0, 0)}
    monkeypatch.setattr(proxy_app.api_cache, "utcnow", lambda: clock["t"])
    captured = fake_get(FakeUpstream(200, b'{"v":1}'))
    client.get("/api/tools/")
    clock["t"] += timedelta(seconds=proxy_app.api_cache.FRESH_SECONDS + 1)
    calls_before_stale = captured["calls"]

    stale_captured = fake_get(FakeUpstream(503, b'{"error":"upstream"}'))
    resp = client.get("/api/tools/")
    assert captured["calls"] == calls_before_stale
    assert stale_captured["calls"] == calls_before_stale
    assert resp.status_code == 200
    assert resp.data == b'{"v":1}'
    assert resp.headers["X-Toolhub-Evolved-Cache"] == "stale"
    assert resp.headers["X-Toolhub-Evolved-Upstream"] == "background"
    assert len(scheduled_revalidations) == 1


@LEGACY_REQUEST_TIME_UPSTREAM
def test_stale_cache_is_not_served_after_stale_window(client, fake_get, monkeypatch):
    clock = {"t": datetime(2026, 1, 1, 12, 0, 0)}
    monkeypatch.setattr(proxy_app.api_cache, "utcnow", lambda: clock["t"])
    fake_get(FakeUpstream(200, b'{"v":1}'))
    client.get("/api/tools/")
    clock["t"] += timedelta(seconds=proxy_app.api_cache.FRESH_SECONDS + proxy_app.api_cache.STALE_SECONDS + 1)

    fake_get(raises=proxy_app.requests.RequestException("timeout"))
    resp = client.get("/api/tools/")
    assert resp.status_code == 502
    assert resp.get_json()["error"] == "upstream unavailable"


@LEGACY_REQUEST_TIME_UPSTREAM
def test_proxy_raises_if_fetch_contract_is_broken(client, monkeypatch):
    monkeypatch.setattr(proxy_app, "_fetch_upstream", lambda *_args: (None, None, None))
    with pytest.raises(RuntimeError):
        client.get("/api/tools/")


@LEGACY_REQUEST_TIME_UPSTREAM
def test_background_revalidation_updates_stale_cache(client, fake_get, fake_background_get, monkeypatch):
    clock = {"t": datetime(2026, 1, 1, 12, 0, 0)}
    monkeypatch.setattr(proxy_app.api_cache, "utcnow", lambda: clock["t"])
    fake_get(FakeUpstream(200, b'{"v":1}'))
    client.get("/api/tools/")
    clock["t"] += timedelta(seconds=proxy_app.api_cache.FRESH_SECONDS + 1)
    stale = proxy_app.api_cache.get("https://toolhub.wikimedia.org/api/tools/", allow_stale=True)
    assert stale is not None

    captured = fake_background_get(FakeUpstream(200, b'{"v":2}'))
    proxy_app._background_revalidate("https://toolhub.wikimedia.org/api/tools/", stale)
    refreshed = proxy_app.api_cache.get("https://toolhub.wikimedia.org/api/tools/")
    assert captured["calls"] == 1
    assert refreshed is not None
    assert refreshed.body == b'{"v":2}'
    assert refreshed.stale is False


@LEGACY_REQUEST_TIME_UPSTREAM
def test_background_revalidation_uses_conditional_headers_for_304(client, fake_get, fake_background_get, monkeypatch):
    clock = {"t": datetime(2026, 1, 1, 12, 0, 0)}
    monkeypatch.setattr(proxy_app.api_cache, "utcnow", lambda: clock["t"])
    fake_get(
        FakeUpstream(
            200,
            b'{"v":1}',
            headers={"etag": '"abc"', "last-modified": "Mon, 01 Jan 2024 00:00:00 GMT"},
        )
    )
    client.get("/api/tools/")
    clock["t"] += timedelta(seconds=proxy_app.api_cache.FRESH_SECONDS + 1)
    stale = proxy_app.api_cache.get("https://toolhub.wikimedia.org/api/tools/", allow_stale=True)
    assert stale is not None

    captured = fake_background_get(FakeUpstream(304, b""))
    proxy_app._background_revalidate("https://toolhub.wikimedia.org/api/tools/", stale)
    assert captured["kwargs"]["headers"]["If-None-Match"] == '"abc"'
    assert captured["kwargs"]["headers"]["If-Modified-Since"] == "Mon, 01 Jan 2024 00:00:00 GMT"
    refreshed = proxy_app.api_cache.get("https://toolhub.wikimedia.org/api/tools/")
    assert refreshed is not None
    assert refreshed.body == b'{"v":1}'
    assert refreshed.stale is False


# ---- static files ----------------------------------------------------------


@pytest.fixture
def source_tree(monkeypatch):
    """Serve public_html/ regardless of whether a dist/ has been built locally.

    _static_root() prefers dist/, where the bundler leaves no main.js — and a
    path the build did not produce is not a 404 here, it is the SPA shell under
    a 200. These two tests went on passing their status assertion while reading
    HTML, so pin the root instead of depending on which tree happens to exist.
    """
    monkeypatch.setattr(proxy_app, "_static_root", lambda: ROOT / "public_html")


def test_existing_asset_is_served(client, source_tree):
    resp = client.get("/main.js")
    assert resp.status_code == 200
    assert "javascript" in resp.headers["Content-Type"], "served the SPA shell, not the asset"
    assert resp.headers["Cache-Control"] == "no-cache"


def test_versioned_asset_is_cached_immutably(client, source_tree):
    resp = client.get("/main.js?v=test-build")
    assert resp.status_code == 200
    assert "javascript" in resp.headers["Content-Type"], "served the SPA shell, not the asset"
    assert resp.headers["Cache-Control"] == "public, max-age=31536000, immutable"


def test_unknown_route_falls_back_to_index(client):
    resp = client.get("/tools/some-tool")
    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "no-cache"
    assert "<!doctype html" in resp.get_data(as_text=True).lower()


def test_serves_from_dist_build_when_present(client, monkeypatch, tmp_path):
    # A built dist/ (production) must be preferred over the raw public_html source.
    dist = tmp_path.resolve()
    (dist / "main.js").write_text("//min\n", encoding="utf-8")
    (dist / "index.html").write_text("<!doctype html><title>min</title>", encoding="utf-8")
    monkeypatch.setattr(proxy_app, "_DIST_DIR", dist)
    assert proxy_app._static_root() == dist
    served = client.get("/main.js")
    assert served.status_code == 200
    assert b"//min" in served.data
    assert b"<title>min</title>" in client.get("/any/spa/route").data  # SPA fallback from dist


def test_missing_locale_catalog_404s_instead_of_serving_the_spa_shell(client):
    # The frontend fetches /i18n/<locale>.json and treats a null body as "not
    # translated yet". Falling through to index.html would answer 200 with HTML,
    # so a routine missing translation would reach JSON.parse and be recorded as
    # a fetch error rather than an absent catalog.
    missing = client.get("/i18n/zz.json")
    assert missing.status_code == 404
    assert b"main.js" not in missing.data, "a missing catalog must not return the SPA shell"
    # The shipped catalog still serves normally.
    shipped = client.get("/i18n/en.json")
    assert shipped.status_code == 200
    assert json.loads(shipped.data)["@metadata"]["message-documentation"] == "qqq"
    # Non-catalog paths keep the SPA fallback.
    assert client.get("/i18n/not-a-catalog").status_code == 200


def test_path_traversal_falls_back_to_index_not_the_file():
    # A path that resolves OUTSIDE public_html must serve index.html, never the
    # target file — the containment guard, belt-and-suspenders to Werkzeug.
    with proxy_app.app.test_request_context("/"):
        resp = proxy_app.static_files("../proxy/app.py")
    resp.direct_passthrough = False  # allow reading the file-backed body in-test
    body = resp.get_data(as_text=True)
    assert "Toolforge webservice for Toolhub Evolved" not in body, "app.py source must never leak"
    assert "<!doctype html" in body.lower()


def test_client_cache_policy_mirrors_the_server_policy():
    """The SPA duplicates the server's freshness windows; fail if they drift.

    public_html/lib/core/api-cache-policy.js owns the client copy so it can
    decide synchronously whether a cached response is still fresh. Two hand-kept
    copies of the same numbers drift, and the failure is silent: the browser
    would serve something the shared cache already considers stale (or refetch
    something it considers fresh). Keep this canonical client module aligned
    with the server policy.
    """
    from backend import api_cache

    source = (ROOT / "public_html" / "lib" / "core" / "api-cache-policy.js").read_text(encoding="utf-8")

    def js_ttl_ms(name: str) -> int:
        # e.g. `const API_SEARCH_TTL_MS = 30 * 60 * 1000;`
        match = re.search(rf"const {name}\s*=\s*([0-9*\s]+);", source)
        assert match, f"{name} not found in api-cache-policy.js — the client policy moved"
        return eval(match.group(1))  # noqa: S307 - digits and '*' only, matched by the regex above

    expected = {
        "API_RECENT_TTL_MS": api_cache.RECENT_FRESH_SECONDS,
        "API_SEARCH_TTL_MS": api_cache.SEARCH_FRESH_SECONDS,
        "API_DETAIL_TTL_MS": api_cache.DETAIL_FRESH_SECONDS,
        "API_CRAWLER_TTL_MS": api_cache.CRAWLER_FRESH_SECONDS,
        "API_CONFIG_TTL_MS": api_cache.CONFIG_FRESH_SECONDS,
        "API_DEFAULT_TTL_MS": api_cache.DEFAULT_FRESH_SECONDS,
        "API_STALE_IF_ERROR_MS": api_cache.STALE_IF_ERROR_SECONDS,
    }
    for js_name, server_seconds in expected.items():
        assert js_ttl_ms(js_name) == server_seconds * 1000, (
            f"{js_name} in api-cache-policy.js disagrees with backend/api_cache.py ({server_seconds}s)"
        )


def test_html_shell_is_gzipped_when_the_client_accepts_it(client):
    """The edge compresses text/javascript and text/css but not text/html.

    The SPA shell therefore went out as ~29 KB of uncompressed markup — measured
    at 852ms of body transfer against a 1.8ms server time — so the app
    compresses it itself.
    """
    compressed = client.get("/", headers={"Accept-Encoding": "gzip"})
    plain = client.get("/", headers={"Accept-Encoding": ""})

    assert compressed.headers["Content-Encoding"] == "gzip"
    assert "Accept-Encoding" in compressed.headers["Vary"]
    assert gzip.decompress(compressed.data) == plain.data
    assert len(compressed.data) < len(plain.data) / 2
    # Content-Length has to describe the bytes actually sent.
    assert int(compressed.headers["Content-Length"]) == len(compressed.data)

    # A client that did not ask keeps the identity encoding.
    assert "Content-Encoding" not in plain.headers


def test_compression_leaves_revalidation_and_small_bodies_alone(client):
    """ETags must keep matching, and tiny payloads are not worth compressing."""
    first = client.get("/", headers={"Accept-Encoding": "gzip"})
    not_modified = client.get("/", headers={"Accept-Encoding": "gzip", "If-None-Match": first.headers["ETag"]})
    # Re-tagging per encoding would make every revalidation miss and turn a free
    # 304 back into a full download.
    assert not_modified.status_code == proxy_app._HTTP_NOT_MODIFIED
    assert not_modified.get_data() == b""
    assert "Content-Encoding" not in not_modified.headers

    proxy_app.api_cache.put_success(
        "https://toolhub.wikimedia.org/api/tools/",
        proxy_app.api_cache.CacheableResponse(
            status=200,
            content_type="application/json",
            body=b'{"small":true}',
        ),
    )
    tiny = client.get("/api/tools/", headers={"Accept-Encoding": "gzip"})
    assert "Content-Encoding" not in tiny.headers, "below one packet, compressing saves nothing"


@LEGACY_REQUEST_TIME_UPSTREAM
def test_large_json_proxy_responses_are_compressed(client, fake_get):
    """The /api proxy relays decoded upstream bodies, so they arrive uncompressed."""
    payload = b'{"results":[' + b'{"name":"tool"},' * 400 + b'{"name":"last"}]}'
    fake_get(FakeUpstream(200, payload))
    resp = client.get("/api/search/tools/", headers={"Accept-Encoding": "gzip"})

    assert resp.headers["Content-Encoding"] == "gzip"
    assert gzip.decompress(resp.data) == payload


def test_compression_skips_responses_it_must_not_touch():
    """Guards on the compressible check, each for a different reason."""
    from flask import Response as FlaskResponse

    big = b"x" * 4000

    already = FlaskResponse(big, content_type="text/plain")
    already.headers["Content-Encoding"] = "br"
    assert proxy_app._compressible(already) is False, "must not double-encode"

    ranged = FlaskResponse(big, content_type="text/plain")
    ranged.headers["Content-Range"] = "bytes 0-3999/8000"
    assert proxy_app._compressible(ranged) is False, "a byte range is not the whole entity"

    # Already-compressed binary formats only get bigger.
    assert proxy_app._compressible(FlaskResponse(big, content_type="image/png")) is False

    streamed = FlaskResponse((chunk for chunk in [big]), content_type="text/plain")
    assert streamed.content_length is None
    assert proxy_app._compressible(streamed) is False, "unknown length: cannot size-check it"

    assert proxy_app._compressible(FlaskResponse(big, content_type="text/plain")) is True


def test_static_files_serve_the_build_time_gzip_twin(tmp_path, monkeypatch):
    """A precompressed twin is served as-is instead of gzipping per request.

    Gzipping in the request path forces the whole body through memory rather
    than off disk, and that is slower on the wire even at equal size — measured
    against production, the same 8.2 KB document took 899ms that way and 483ms
    from its twin. tools/build_dist.py stores the .gz once per deploy instead.
    """
    root = tmp_path / "dist"
    (root / "lib").mkdir(parents=True)
    body = b"// module\n" + b"x" * 4000
    (root / "lib" / "app.js").write_bytes(body)
    (root / "lib" / "app.js.gz").write_bytes(gzip.compress(body, 9, mtime=0))
    # No twin for this one: it must still be served, compressed the old way.
    (root / "lib" / "other.js").write_bytes(body)
    monkeypatch.setattr(proxy_app, "_static_root", lambda: root)

    with proxy_app.app.test_client() as c:
        packed = c.get("/lib/app.js?v=abc", headers={"Accept-Encoding": "gzip"})
        plain = c.get("/lib/app.js?v=abc", headers={"Accept-Encoding": ""})
        fallback = c.get("/lib/other.js?v=abc", headers={"Accept-Encoding": "gzip"})

        assert packed.headers["Content-Encoding"] == "gzip"
        assert gzip.decompress(packed.data) == body, "twin does not decode to the original"
        # The client needs the type of what it gets after decoding, not of the
        # .gz that was actually read off disk.
        assert packed.headers["Content-Type"].startswith(("text/javascript", "application/javascript"))
        assert "Accept-Encoding" in packed.headers["Vary"]
        assert packed.headers["Cache-Control"] == proxy_app._VERSIONED_STATIC_CACHE

        # A client that did not ask for gzip still gets the plain file.
        assert "Content-Encoding" not in plain.headers
        assert plain.data == body

        # Without a twin, the request-time path still compresses.
        assert fallback.headers["Content-Encoding"] == "gzip"
        assert gzip.decompress(fallback.data) == body

        # Revalidation has to keep working, or every reload is a full download.
        again = c.get(
            "/lib/app.js?v=abc",
            headers={"Accept-Encoding": "gzip", "If-None-Match": packed.headers["ETag"]},
        )
        assert again.status_code == proxy_app._HTTP_NOT_MODIFIED
        assert again.get_data() == b""


def test_the_spa_shell_is_served_from_its_twin_on_every_entry_point(tmp_path, monkeypatch):
    """The document takes the twin path too, not just files that exist on disk.

    `/` carries an empty path, so the is_file() branch that reaches _send_static
    never runs for it, and the shell stayed on the request-time gzip after every
    other asset had moved off it — the single most requested document on the
    site. Every cold deep link lands here as well: it matches no file, so it is
    served the shell by the same line.
    """
    root = tmp_path / "dist"
    root.mkdir()
    body = b"<!doctype html><title>shell</title>" + b"<!-- pad -->" * 400
    (root / "index.html").write_bytes(body)
    (root / "index.html.gz").write_bytes(gzip.compress(body, 9, mtime=0))
    monkeypatch.setattr(proxy_app, "_static_root", lambda: root)

    with proxy_app.app.test_client() as c:
        for url in ("/", "/tools/some-tool", "/skills", "/statistics"):
            served = c.get(url, headers={"Accept-Encoding": "gzip"})
            assert served.headers["Content-Encoding"] == "gzip", url
            # One decompress, not two: compress_response() must leave a body
            # that already carries Content-Encoding alone.
            assert gzip.decompress(served.data) == body, url
            assert served.headers["Content-Type"].startswith("text/html"), url
            assert "Accept-Encoding" in served.headers["Vary"], url
            assert served.headers["Cache-Control"] == proxy_app._REVALIDATED_STATIC_CACHE, url

        # A client that did not ask for gzip still gets the shell.
        plain = c.get("/", headers={"Accept-Encoding": ""})
        assert "Content-Encoding" not in plain.headers
        assert plain.data == body


def test_legacy_skill_links_redirect_to_the_skills_page(client):
    response = client.get("/search?artifact_type=skill")
    assert response.status_code == 302
    assert response.headers["Location"] == "/skills"
    assert response.headers["Cache-Control"] == "no-store"

    response = client.get("/search/?q=page+%26+revision&artifact_type=skill&page=2&artifact_id=skill%3Apageviews")
    assert response.headers["Location"] == "/skills?q=page+%26+revision&page=2&artifact_id=skill%3Apageviews"
    assert client.get("/search?artifact_type=tool&q=page").status_code == 200


def test_the_spa_shell_falls_back_when_no_twin_was_built(tmp_path, monkeypatch):
    """Serving raw public_html/ has no .gz beside anything, and must still work.

    deploy.sh treats the dist build as best-effort: a failure there leaves the
    source tree being served, where the twins do not exist.
    """
    root = tmp_path / "public_html"
    root.mkdir()
    body = b"<!doctype html><title>shell</title>" + b"<!-- pad -->" * 400
    (root / "index.html").write_bytes(body)
    monkeypatch.setattr(proxy_app, "_static_root", lambda: root)

    with proxy_app.app.test_client() as c:
        served = c.get("/", headers={"Accept-Encoding": "gzip"})

    assert served.headers["Content-Encoding"] == "gzip", "request-time gzip still applies"
    assert gzip.decompress(served.data) == body


def test_a_twin_with_no_plain_file_is_still_current(tmp_path):
    """With nothing to compare against, the twin is all there is.

    stat() on the missing plain file raises, and treating that as "stale" would
    make an orphaned twin unservable rather than falling back to the only copy.
    """
    root = tmp_path / "dist"
    root.mkdir()
    packed = root / "orphan.json.gz"
    packed.write_bytes(gzip.compress(b"{}", 9, mtime=0))
    assert proxy_app._twin_is_current(packed, root / "orphan.json") is True


def test_gzip_twin_of_an_unknown_extension_keeps_the_sent_content_type(tmp_path, monkeypatch):
    """An extension mimetypes cannot guess must not blank the Content-Type.

    The twin is sent as `<path>.gz`, so the header has to be corrected to the
    type of the decoded body — but only when there is a type to correct it to.
    """
    root = tmp_path / "dist"
    root.mkdir()
    body = b"opaque payload" + b" " * 2000
    (root / "blob.unknownext").write_bytes(body)
    (root / "blob.unknownext.gz").write_bytes(gzip.compress(body, 9, mtime=0))
    monkeypatch.setattr(proxy_app, "_static_root", lambda: root)

    with proxy_app.app.test_client() as c:
        served = c.get("/blob.unknownext", headers={"Accept-Encoding": "gzip"})
    assert served.status_code == 200
    assert served.headers["Content-Encoding"] == "gzip"
    assert gzip.decompress(served.data) == body


def test_a_stale_gzip_twin_is_ignored(tmp_path, monkeypatch):
    """A twin older than its file must not be served.

    build_dist writes both together, so this only arises when something else
    rewrites a file in place — correcting a generated release manifest, say.
    The stale twin would otherwise win for every client that accepts gzip,
    which is all of them, and the correction would appear to have no effect.
    """
    root = tmp_path / "dist"
    root.mkdir()
    stale = b'{"note": "old"}' + b" " * 2000
    fresh = b'{"note": "corrected"}' + b" " * 2000
    (root / "data.json").write_bytes(stale)
    (root / "data.json.gz").write_bytes(gzip.compress(stale, 9, mtime=0))
    monkeypatch.setattr(proxy_app, "_static_root", lambda: root)

    with proxy_app.app.test_client() as c:
        served = c.get("/data.json", headers={"Accept-Encoding": "gzip"})
        assert gzip.decompress(served.data) == stale, "twin should be served while it is current"

        # Rewrite only the plain file, leaving the twin behind.
        (root / "data.json").write_bytes(fresh)
        os.utime(root / "data.json.gz", (0, 0))

        corrected = c.get("/data.json", headers={"Accept-Encoding": "gzip"})
        body = (
            gzip.decompress(corrected.data) if corrected.headers.get("Content-Encoding") == "gzip" else corrected.data
        )
        assert body == fresh, "a stale twin was served instead of the corrected file"


def test_local_proxy_applies_read_rate_limit(client, monkeypatch):
    monkeypatch.setattr(proxy_app.security, "read_rate_limited", lambda _address: True)

    response = client.get("/api/tools/")

    assert response.status_code == 429
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Retry-After"]


def test_local_proxy_can_serve_a_stale_but_usable_replica_row(client):
    url = "https://toolhub.wikimedia.org/api/tools/"
    proxy_app.api_cache.put_success(
        url,
        proxy_app.api_cache.CacheableResponse(200, "application/json", b'{"stale":true}'),
        fresh_seconds=-1,
        stale_if_error_seconds=60,
    )

    response = client.get("/api/tools/")

    assert response.status_code == 200
    assert response.get_json() == {"stale": True}
    assert response.headers["X-Toolhub-Evolved-Cache"] == "stale"


# ---- robots ----------------------------------------------------------------


def test_robots_txt_is_served_as_itself_and_not_as_the_spa_shell(client):
    """A path that exists must win over the clean-route fallback.

    Every unmatched path answers with index.html so deep links work, and a
    crawler handed HTML under /robots.txt reads it as "no rules" rather than as
    an error -- the file would be silently absent while appearing to be served.
    """
    resp = client.get("/robots.txt")

    assert resp.status_code == 200
    assert resp.headers["Content-Type"].startswith("text/plain")
    assert b"<!doctype html" not in resp.data.lower()


def test_robots_txt_withholds_the_duplicate_and_expensive_routes(client):
    """The rules that exist to keep the crawl off three copies of one catalogue.

    /edit and /history restate a tool's own page, and faceted search asks for ten
    paginated queries at once. Losing any of these lines silently restores the
    crawl volume this file was added to remove, and nothing else would notice.
    """
    body = client.get("/robots.txt").data.decode("utf-8")
    directives = {line.strip() for line in body.splitlines() if not line.lstrip().startswith("#")}

    assert "User-agent: *" in directives
    for rule in ("Disallow: /*/edit", "Disallow: /*/history", "Disallow: /search", "Disallow: /v1/"):
        assert rule in directives, f"{rule} is the point of the file"
