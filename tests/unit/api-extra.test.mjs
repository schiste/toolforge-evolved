// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { afterEach, beforeEach, test, vi } from "vitest";
import { installStorage } from "./_storage-setup.mjs";
import * as api from "../../public_html/lib/core/api.js";
import { API_STORAGE_MAX_ENTRIES } from "../../public_html/lib/core/api-cache-policy.js";
import { FRONTEND_TIMINGS, resetFrontendTimingsForTests } from "../../public_html/lib/core/diagnostics.js";
import * as session from "../../public_html/lib/core/session.js";
import { demoStore, DEMO_KEYS, recentOwnerCacheGet, recentOwnerCacheSet } from "../../public_html/lib/core/store.js";

let originalFetch;
beforeEach(() => {
	installStorage();
	api.clearApiCache();
	resetFrontendTimingsForTests();
	originalFetch = globalThis.fetch;
	session.applyExp(false);
	session.setServerUser(null);
});
afterEach(() => {
	globalThis.fetch = originalFetch;
	api.clearApiCache();
	resetFrontendTimingsForTests();
	session.applyExp(false);
	session.setServerUser(null);
});

const tick = () =>
	new Promise((r) => {
		setTimeout(r, 5);
	});

// ----------------------------------------------------------------- scalars
test("firstUrl treats empty string as no url", () => {
	assert.equal(api.firstUrl(""), null);
	assert.equal(api.firstUrl(0), null);
	assert.equal(api.firstUrl("https://x.example"), "https://x.example");
	assert.equal(api.firstUrl([{ url: "https://a.example" }]), "https://a.example");
	assert.equal(api.firstUrl(["https://b.example"]), "https://b.example");
});

test("isNewTool reflects the demo new-tool overlay", () => {
	demoStore.set(DEMO_KEYS.toolNew, { IN: { title: "t" } });
	assert.equal(api.isNewTool("IN"), true);
	assert.equal(api.isNewTool("nope"), false);
});

test("backendErrorMessage prefers actionable backend payload details", () => {
	assert.equal(
		api.backendErrorMessage(new api.BackendError(400, "/v1/x", { details: { message: "Bad URL" } })),
		"Bad URL"
	);
	assert.equal(api.backendErrorMessage(new api.BackendError(403, "/v1/x", { error: "Denied" })), "Denied");
	assert.equal(
		api.backendErrorMessage(new api.BackendError(500, "/v1/x", { details: { code: "upstream" } })),
		'{"code":"upstream"}'
	);
	assert.equal(api.backendErrorMessage(new api.BackendError(500, "/v1/x", null)), "{}");
	assert.equal(api.backendErrorMessage(new Error("Network down")), "Network down");
	assert.equal(api.backendErrorMessage("plain failure"), "plain failure");
	const backendError = new api.BackendError(422, "/v1/x", { field: "url" });
	assert.deepEqual(api.backendErrorBody(backendError), { field: "url" });
	assert.equal(api.backendErrorBody(new Error("not backend")), null);
});

test("backendErrorExplanation gives platform-independent next steps", () => {
	assert.match(
		api.backendErrorExplanation(new api.BackendError(401, "/v1/write/tools/", { reauth: true })),
		/authorization has expired.*Sign in again.*write access/i
	);
	assert.match(
		api.backendErrorExplanation(new api.BackendError(403, "/v1/write/tools/", { error: "bad CSRF token" })),
		/security session is stale.*Reload the page/i
	);
	assert.match(
		api.backendErrorExplanation(
			new api.BackendError(422, "/v1/write/tools/", {
				validationErrors: [
					{ field: "name", message: "This field is required" },
					{ field: "url", message: "Enter a valid URL" }
				]
			})
		),
		/name: This field is required; url: Enter a valid URL/i
	);
	assert.match(
		api.backendErrorExplanation({
			result: "local_fallback",
			status: 502,
			lastError: "official Toolhub is unavailable"
		}),
		/temporarily unavailable.*retry/i
	);
	assert.match(
		api.backendErrorExplanation(new TypeError("Failed to fetch")),
		/Could not reach Toolhub Evolved.*connection/i
	);
	assert.match(
		api.backendErrorExplanation(new Error("Toolhub OAuth grant is required")),
		/authorization has expired.*grant Toolhub write access/i
	);
});

test("backendWriteJson handles empty writes, invalid JSON bodies, and backend errors", async () => {
	const seen = [];
	let cancellations = 0;
	globalThis.fetch = async (url, opts) => {
		seen.push({ url: String(url), opts });
		return {
			ok: true,
			status: 204,
			body: { cancel: () => (cancellations += 1) },
			json: async () => ({ should: "not parse" })
		};
	};
	assert.equal(await api.backendWriteJson("DELETE", "/v1/empty/", undefined, "csrf"), null);
	assert.equal(seen[0].opts.body, undefined);
	assert.equal(seen[0].opts.headers["X-CSRF-Token"], "csrf");
	assert.equal(cancellations, 1);

	globalThis.fetch = async () => ({
		ok: true,
		status: 200,
		body: { cancel: () => (cancellations += 1) },
		json: async () => {
			throw new Error("not json");
		}
	});
	assert.equal(await api.backendWriteJson("POST", "/v1/not-json/", { ok: true }, "csrf"), null);
	assert.equal(cancellations, 2);

	globalThis.fetch = async () => ({
		ok: false,
		status: 400,
		body: { cancel: () => (cancellations += 1) },
		json: async () => ({ error: "Bad write" })
	});
	await assert.rejects(
		() => api.backendWriteJson("POST", "/v1/bad/", { name: "x" }, "csrf"),
		(error) => {
			assert.ok(error instanceof api.BackendError);
			assert.equal(error.status, 400);
			assert.deepEqual(error.body, { error: "Bad write" });
			return true;
		}
	);
	assert.equal(cancellations, 3);
});

test("backendGetJson dedupes public search and graph reads without caching private v1 reads", async () => {
	let calls = 0;
	globalThis.fetch = async (url) => {
		calls += 1;
		return { ok: true, json: async () => ({ url: String(url), calls }) };
	};

	const path = "/v1/search/tools/?q=cite";
	const [first, second] = await Promise.all([api.backendGetJson(path), api.backendGetJson(path)]);
	assert.equal(calls, 1);
	assert.equal(first.calls, 1);
	assert.equal(second.calls, 1);
	const cached = await api.backendGetJson(path);
	assert.equal(cached.calls, 1);
	assert.equal(calls, 1);

	const otherSearch = await api.backendGetJson("/v1/search/tools/?q=map");
	const graphPath = "/v1/graph/?limit=250&groupBy=similarity";
	const [graphFirst, graphSecond] = await Promise.all([api.backendGetJson(graphPath), api.backendGetJson(graphPath)]);
	const graphCached = await api.backendGetJson(graphPath);
	const privateFirst = await api.backendGetJson("/v1/user/export/");
	const privateSecond = await api.backendGetJson("/v1/user/export/");
	assert.equal(otherSearch.calls, 2);
	assert.equal(graphFirst.calls, 3);
	assert.equal(graphSecond.calls, 3);
	assert.equal(graphCached.calls, 3);
	assert.equal(privateFirst.calls, 4);
	assert.equal(privateSecond.calls, 5);
});

// ----------------------------------------------------------------- fetchJson retries
test("cachedCanonicalTools preserves search filters and normalizes only catalog records", async () => {
	const catalogRecord = { name: "citation finder", title: "Citation Finder", url: "https://example.test/" };
	const requests = [];
	globalThis.fetch = async (input) => {
		const url = new URL(String(input), "https://toolhub-evolved.test");
		assert.equal(url.pathname, "/v1/canonical/tools/");
		requests.push(Object.fromEntries(url.searchParams));
		return Response.json(
			requests.length === 1 ? { results: [null, { name: "missing-record" }, { record: catalogRecord }] } : null
		);
	};

	const result = await api.cachedCanonicalTools({
		names: ["citation finder", "", "archive"],
		q: "journal & news",
		includeArchived: true,
		statuses: ["active", "archived"],
		limit: 5
	});
	assert.equal(result.length, 1);
	assert.equal(result[0].name, "citation finder");
	assert.equal(result[0].title, "Citation Finder");
	assert.deepEqual(result[0].canonicalRecord, catalogRecord);

	assert.deepEqual(await api.cachedCanonicalTools({ names: ["citation finder", "archive"] }), []);
	assert.deepEqual(await api.cachedCanonicalTools({ statuses: [] }), []);
	assert.deepEqual(await api.cachedCanonicalTools(), []);
	assert.deepEqual(requests, [
		{
			names: "citation finder,archive",
			q: "journal & news",
			include_archived: "1",
			status: "active,archived",
			limit: "5"
		},
		{ names: "citation finder,archive", limit: "2" },
		{ status: "", limit: "24" },
		{ limit: "24" }
	]);
});

test("apiGet retries network errors with exact backoff and rethrows after the cap", async () => {
	const sleeps = [];
	const realSetTimeout = globalThis.setTimeout;
	vi.stubGlobal("setTimeout", (fn, ms) => {
		if (ms === api.READ_TIMEOUT_MS) return realSetTimeout(fn, ms);
		sleeps.push(ms);
		fn();
		return 0;
	});
	let calls = 0;
	globalThis.fetch = async () => {
		calls += 1;
		throw new Error("netfail");
	};
	try {
		await assert.rejects(api.apiGet("/net-retry/", { n: "1" }), /netfail/);
		assert.equal(calls, 3);
		assert.deepEqual(sleeps, [200, 400]);
	} finally {
		vi.unstubAllGlobals();
	}
});

test("apiGet retries 502/503/504 with exact backoff and rethrows API <status>", async () => {
	const sleeps = [];
	const realSetTimeout = globalThis.setTimeout;
	vi.stubGlobal("setTimeout", (fn, ms) => {
		if (ms === api.READ_TIMEOUT_MS) return realSetTimeout(fn, ms);
		sleeps.push(ms);
		fn();
		return 0;
	});
	let calls = 0;
	globalThis.fetch = async () => {
		calls += 1;
		return { ok: false, status: 503 };
	};
	try {
		await assert.rejects(api.apiGet("/status-retry/", { n: "1" }), /API 503/);
		assert.equal(calls, 3);
		assert.deepEqual(sleeps, [200, 400]);
	} finally {
		vi.unstubAllGlobals();
	}
});

test("failed API reads cancel response bodies instead of retaining connections", async () => {
	let cancellations = 0;
	globalThis.fetch = async () => ({
		ok: false,
		status: 503,
		body: {
			cancel() {
				cancellations += 1;
				return Promise.resolve();
			}
		}
	});

	await assert.rejects(() => api.apiGet("/discard-api-body/"), /API 503/);
	assert.equal(cancellations, 3, "each retry must release its failed response body");

	globalThis.fetch = async () => ({
		ok: false,
		status: 500,
		body: {
			cancel() {
				cancellations += 1;
				return Promise.resolve();
			}
		}
	});
	assert.equal(await api.backendGetJson("/discard-backend-body/"), null);
	assert.equal(cancellations, 4, "backend reads must release non-success responses too");
});

test("fetchJson sends the JSON Accept header to the proxied /api URL", async () => {
	let seenUrl, seenOpts;
	globalThis.fetch = async (url, opts) => {
		seenUrl = url;
		seenOpts = opts;
		return { ok: true, json: async () => ({ ok: 1 }) };
	};
	await api.apiGet("/hdr-probe/", { a: "b" });
	assert.equal(seenUrl, "/v1/catalog/hdr-probe/?a=b");
	assert.deepEqual(seenOpts.headers, { Accept: "application/json" });
	assert.ok(seenOpts.signal instanceof AbortSignal);

	// Without params there is no query string.
	await api.apiGet("/hdr-noparams/");
	assert.equal(seenUrl, "/v1/catalog/hdr-noparams/");
});

test("apiGetResponse exposes raw API responses with the JSON Accept header", async () => {
	let seenUrl, seenOpts;
	globalThis.fetch = async (url, opts) => {
		seenUrl = url;
		seenOpts = opts;
		return new Response('{"ok":true}', {
			status: 202,
			headers: { "content-type": "application/json", "x-toolhub-evolved-cache": "hit" }
		});
	};
	const raw = await api.apiGetResponse("/api/schema/");
	assert.equal(seenUrl, "/api/schema/");
	assert.deepEqual(seenOpts.headers, { Accept: "application/json" });
	assert.ok(seenOpts.signal instanceof AbortSignal);
	assert.equal(raw.status, 202);
	assert.equal(raw.headers.get("x-toolhub-evolved-cache"), "hit");
	assert.deepEqual(await raw.json(), { ok: true });
});

test("read timeout aborts a stalled API request without retrying", async () => {
	vi.useFakeTimers();
	let calls = 0;
	globalThis.fetch = (_url, opts) => {
		calls += 1;
		return new Promise((_resolve, reject) => {
			opts.signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), {
				once: true
			});
		});
	};
	try {
		const pending = api.apiGet("/stalled/");
		const rejection = assert.rejects(pending, (error) => error?.name === "TimeoutError");
		await vi.advanceTimersByTimeAsync(api.READ_TIMEOUT_MS);
		await rejection;
		assert.equal(calls, 1);
	} finally {
		vi.useRealTimers();
	}
});

test("read timeout composes with caller cancellation", async () => {
	const caller = new AbortController();
	let receivedSignal;
	globalThis.fetch = (_url, opts) => {
		receivedSignal = opts.signal;
		return new Promise((_resolve, reject) => {
			opts.signal.addEventListener("abort", () => reject(opts.signal.reason), { once: true });
		});
	};
	const pending = api.apiGetResponse("/api/stalled/", { signal: caller.signal });
	caller.abort(new DOMException("Caller stopped", "AbortError"));
	await assert.rejects(pending, (error) => error?.name === "AbortError");
	assert.equal(receivedSignal.aborted, true);
});

test("fetchRead claims a preflight response once, leaving other preflights untouched", async () => {
	const url = "/api/tools/prefetched/";
	const response = new Response("warm");
	const other = Promise.resolve(new Response("other"));
	const started = new Map([
		[url, Promise.resolve(response)],
		["/api/other/", other]
	]);
	vi.stubGlobal("__preflight", started);
	globalThis.fetch = vi.fn(async () => new Response("network"));
	try {
		const cold = await api.fetchRead("/api/no-preflight/");
		assert.equal(await cold.text(), "network");
		assert.equal(await api.fetchRead(url), response);
		assert.deepEqual([...started], [["/api/other/", other]]);
		const repeated = await api.fetchRead(url);
		assert.equal(await repeated.text(), "network");
		assert.deepEqual(
			globalThis.fetch.mock.calls.map(([input]) => input),
			["/api/no-preflight/", url]
		);
	} finally {
		vi.unstubAllGlobals();
	}
});

test("fetchRead times out a preflight and cancels its body if it arrives late", async () => {
	const url = "/api/tools/stalled-preflight/";
	const { promise, resolve } = Promise.withResolvers();
	vi.stubGlobal("__preflight", new Map([[url, promise]]));
	globalThis.fetch = vi.fn();
	vi.useFakeTimers();
	try {
		const request = api.fetchRead(url);
		const rejection = assert.rejects(request, { name: "TimeoutError", message: "Read timed out" });
		await vi.advanceTimersByTimeAsync(api.READ_TIMEOUT_MS);
		await rejection;
		const cancel = vi.fn(() => Promise.reject(new Error("stream already closed")));
		resolve({ body: { cancel } });
		await Promise.resolve();
		assert.equal(cancel.mock.calls.length, 1);
		assert.equal(globalThis.fetch.mock.calls.length, 0);
	} finally {
		vi.useRealTimers();
		vi.unstubAllGlobals();
	}
});

// ----------------------------------------------------------------- SWR cache
test("apiCachePolicy classifies endpoint volatility", () => {
	// Long windows on purpose: the shared cache evicts on Toolhub's recent-change
	// feed, so a short window adds revalidations without adding freshness. These
	// mirror backend/api_cache.py — tests/proxy/test_app.py fails if they drift.
	const day = 86400000;
	assert.deepEqual(api.apiCachePolicy("/api/recent/"), { freshMs: 5 * 60000, staleIfErrorMs: day });
	assert.deepEqual(api.apiCachePolicy("/api/search/tools/?q=wiki"), { freshMs: 30 * 60000, staleIfErrorMs: day });
	assert.deepEqual(api.apiCachePolicy("/api/tools/citoid/"), { freshMs: 6 * 3600000, staleIfErrorMs: day });
	assert.deepEqual(api.apiCachePolicy("/api/lists/123/"), { freshMs: 6 * 3600000, staleIfErrorMs: day });
	assert.deepEqual(api.apiCachePolicy("/api/schema/"), { freshMs: day, staleIfErrorMs: day });
});

test("apiGet caches, serves fresh hits without refetching, and revalidates stale entries", async () => {
	let now = 5_000_000;
	const nowSpy = vi.spyOn(Date, "now").mockImplementation(() => now);
	let calls = 0;
	const payloads = [{ v: "a" }, { v: "b" }];
	globalThis.fetch = async () => {
		const body = payloads[Math.min(calls, payloads.length - 1)];
		calls += 1;
		return { ok: true, json: async () => body };
	};
	try {
		const url = "/swr-1/";
		const d1 = await api.apiGet(url);
		assert.equal(d1.v, "a");
		assert.equal(calls, 1);

		// fresh hit: no refetch
		const d2 = await api.apiGet(url);
		assert.equal(d2.v, "a");
		assert.equal(calls, 1);

		// advance exactly the TTL => stale; returns stale value immediately and
		// kicks off a background revalidate that replaces the cache.
		now += api.apiCachePolicy("/api/swr-1/").freshMs;
		const d3 = await api.apiGet(url);
		assert.equal(d3.v, "a");
		await tick();
		assert.equal(calls, 2); // revalidate fetched
		const d4 = await api.apiGet(url);
		assert.equal(d4.v, "b"); // cache updated (inflight was cleared in finally)
	} finally {
		nowSpy.mockRestore();
	}
});

test("apiGet serves persisted public GET cache after hard refresh and refreshes in the background", async () => {
	let now = 7_000_000;
	const nowSpy = vi.spyOn(Date, "now").mockImplementation(() => now);
	let calls = 0;
	const events = [];
	const onRefresh = (e) => events.push(e.detail.state);
	globalThis.fetch = async () => {
		calls += 1;
		const body = calls === 1 ? { v: "old" } : { v: "new" };
		return { ok: true, json: async () => body };
	};
	document.addEventListener("toolhub:api-cache-refresh", onRefresh);
	try {
		const first = await api.apiGet("/recent/");
		assert.equal(first.v, "old");
		// The storage write is debounced to idle; flush it so the reimport below
		// genuinely reads a persisted cache, as a hard refresh would.
		api.flushApiCache();
		assert.ok(localStorage.getItem("toolhub-api-cache:v1"));

		now += api.apiCachePolicy("/api/recent/").freshMs;
		const hardRefreshApi = await import("../../public_html/lib/core/api.js?hard-refresh-test");
		const stale = await hardRefreshApi.apiGet("/recent/");
		assert.equal(stale.v, "old");
		assert.equal(events[0], "start");

		await tick();
		assert.ok(events.includes("success"));
		assert.ok(
			FRONTEND_TIMINGS.some((entry) => entry.name === "stale-cache-served" && entry.detail.source === "browser")
		);
		assert.ok(
			FRONTEND_TIMINGS.some(
				(entry) => entry.name === "fresh-refresh-completed" && entry.detail.url === "/v1/catalog/recent/"
			)
		);
		const refreshed = await hardRefreshApi.apiGet("/recent/");
		assert.equal(refreshed.v, "new");
		assert.equal(calls, 2);
	} finally {
		document.removeEventListener("toolhub:api-cache-refresh", onRefresh);
		nowSpy.mockRestore();
	}
});

test("apiGet does not persist responses carrying review-bound snapshot references", async () => {
	let calls = 0;
	globalThis.fetch = async () =>
		new Response(JSON.stringify({ revision: ++calls }), {
			headers: { "Cache-Control": "no-store" }
		});
	const path = "/tools/linked/";
	const first = await api.apiGet(path);
	assert.equal(first.revision, 1);
	assert.equal(api.apiCached(path), false);
	const second = await api.apiGet(path);
	assert.equal(second.revision, 2);
});

test("apiGet treats server-stale cache as visible data and follows up for fresh data", async () => {
	vi.useFakeTimers();
	const events = [];
	const onRefresh = (e) => events.push(e.detail.state);
	let calls = 0;
	globalThis.fetch = async () => {
		calls += 1;
		const serverStale = calls === 1;
		return {
			ok: true,
			headers: { get: (name) => (name === "X-Toolhub-Evolved-Cache" && serverStale ? "stale" : "hit") },
			json: async () => ({ v: serverStale ? "old" : "new" })
		};
	};
	document.addEventListener("toolhub:api-cache-refresh", onRefresh);
	try {
		const first = await api.apiGet("/server-stale/");
		assert.equal(first.v, "old");
		assert.deepEqual(events, ["server-background"]);
		assert.ok(
			FRONTEND_TIMINGS.some((entry) => entry.name === "first-api-response" && entry.detail.cache === "stale")
		);
		assert.ok(
			FRONTEND_TIMINGS.some((entry) => entry.name === "stale-cache-served" && entry.detail.source === "server")
		);

		await vi.advanceTimersByTimeAsync(1200);
		assert.deepEqual(events, ["server-background", "start", "success"]);
		assert.equal(calls, 2);
		assert.ok(
			FRONTEND_TIMINGS.some(
				(entry) => entry.name === "fresh-refresh-completed" && entry.detail.url === "/v1/catalog/server-stale/"
			)
		);

		const refreshed = await api.apiGet("/server-stale/");
		assert.equal(refreshed.v, "new");
		assert.equal(calls, 2);
	} finally {
		document.removeEventListener("toolhub:api-cache-refresh", onRefresh);
		vi.useRealTimers();
	}
});

test("server-stale followups are bounded with the process-local caches", async () => {
	vi.useFakeTimers();
	let calls = 0;
	globalThis.fetch = async () => {
		calls += 1;
		return {
			ok: true,
			headers: { get: () => "stale" },
			json: async () => ({ calls })
		};
	};
	try {
		for (let i = 0; i < API_STORAGE_MAX_ENTRIES + 1; i += 1) {
			await api.apiGet(`/server-stale-bound-${i}/`);
		}
		await vi.advanceTimersByTimeAsync(1200);
		// The oldest scheduled followup was evicted when the extra URL arrived.
		assert.equal(calls, API_STORAGE_MAX_ENTRIES + 1 + API_STORAGE_MAX_ENTRIES);
	} finally {
		vi.useRealTimers();
	}
});

test("apiGet discards cached data beyond the stale-if-error window", async () => {
	let now = 8_000_000;
	const nowSpy = vi.spyOn(Date, "now").mockImplementation(() => now);
	let calls = 0;
	globalThis.fetch = async () => {
		calls += 1;
		return { ok: true, json: async () => ({ calls }) };
	};
	try {
		const path = "/tools/cached-detail/";
		const first = await api.apiGet(path);
		assert.equal(first.calls, 1);

		const policy = api.apiCachePolicy("/api/tools/cached-detail/");
		now += policy.freshMs + policy.staleIfErrorMs + 1;
		const refreshed = await api.apiGet(path);
		assert.equal(refreshed.calls, 2);
		assert.equal(calls, 2);
	} finally {
		nowSpy.mockRestore();
	}
});

test("apiCached recognizes a persisted query through the end of its usable lifetime without requesting it", async () => {
	const clock = vi.spyOn(Date, "now").mockReturnValue(50_000_000);
	const request = vi.fn(async () => Response.json({ records: [] }));
	globalThis.fetch = request;
	const path = "/search/tools/";
	const params = { q: "cite new" };
	const url = "/v1/catalog/search/tools/?q=cite+new";
	try {
		// Import the fresh instance before seeding storage. Its first read is lazy,
		// and no idle write can run between the flush and the synchronous probe.
		const reloaded = await import("../../public_html/lib/core/api.js?cache-probe-test");
		assert.equal(api.apiCached(path, params), false);
		await api.apiGet(path, params);
		api.flushApiCache();
		assert.equal(reloaded.apiCached(path, params), true);
		assert.equal(reloaded.apiCached(path), false);
		assert.equal(reloaded.apiCached(path, { q: "other" }), false);

		const policy = api.apiCachePolicy(url);
		const usableUntil = Date.now() + policy.freshMs + policy.staleIfErrorMs;
		clock.mockReturnValue(usableUntil);
		assert.equal(reloaded.apiCached(path, params), true);
		clock.mockReturnValue(usableUntil + 1);
		assert.equal(reloaded.apiCached(path, params), false);
		assert.deepEqual(
			request.mock.calls.map(([input]) => input),
			[url]
		);
	} finally {
		clock.mockRestore();
	}
});

test("apiFetch dedupes concurrent requests for the same url", async () => {
	let calls = 0;
	globalThis.fetch = async () => {
		calls += 1;
		return { ok: true, json: async () => ({ v: "x" }) };
	};
	const url = "/dedupe-1/";
	const [a, b] = await Promise.all([api.apiGet(url), api.apiGet(url)]);
	assert.equal(a.v, "x");
	assert.equal(b.v, "x");
	assert.equal(calls, 1);
});

test("persisted API cache stays inside a total storage budget, newest first", async () => {
	// One ~120k-char payload per URL: enough of them to blow past any origin
	// quota if only the per-entry cap applied.
	const big = { rows: Array.from({ length: 3000 }, (_, i) => `row-${i}-${"x".repeat(30)}`) };
	globalThis.fetch = async () => ({ ok: true, json: async () => big });
	// Distinct timestamps, so "newest first" is an observable ordering rather
	// than whatever order a stable sort happened to preserve.
	let now = 9_000_000;
	const nowSpy = vi.spyOn(Date, "now").mockImplementation(() => now);
	try {
		for (let i = 0; i < 40; i += 1) {
			now += 1;
			await api.apiGet(`/budget-${i}/`);
		}
		api.flushApiCache();

		const raw = localStorage.getItem("toolhub-api-cache:v1");
		const stored = JSON.parse(raw);
		assert.ok(raw.length <= 1200000, `payload ${raw.length} chars exceeds the budget`);
		assert.ok(stored.entries.length > 0, "budget must still admit the newest entries");
		assert.ok(stored.entries.length < 40, "budget must drop the oldest entries");
		assert.equal(stored.entries[0][0], "/v1/catalog/budget-39/");
	} finally {
		nowSpy.mockRestore();
	}
});

test("process-local API caches evict old query keys", async () => {
	let calls = 0;
	globalThis.fetch = async () => {
		calls += 1;
		return { ok: true, json: async () => ({ calls }) };
	};

	for (let i = 0; i < API_STORAGE_MAX_ENTRIES + 1; i += 1) {
		await api.apiGet("/search/tools/", { q: `memory-bound-${i}` });
	}
	assert.equal(calls, API_STORAGE_MAX_ENTRIES + 1);

	// The first query fell out of the FIFO cache and must fetch again.
	await api.apiGet("/search/tools/", { q: "memory-bound-0" });
	assert.equal(calls, API_STORAGE_MAX_ENTRIES + 2);
});

test("clearApiCache evicts cached GET data", async () => {
	let calls = 0;
	globalThis.fetch = async () => {
		calls += 1;
		return { ok: true, json: async () => ({ calls }) };
	};
	const first = await api.apiGet("/cache-clear/");
	const cached = await api.apiGet("/cache-clear/");
	// The storage write is debounced to idle; flush it to observe the result.
	api.flushApiCache();
	assert.ok(localStorage.getItem("toolhub-api-cache:v1"));
	api.clearApiCache();
	assert.equal(localStorage.getItem("toolhub-api-cache:v1"), null);
	const refreshed = await api.apiGet("/cache-clear/");
	assert.equal(first.calls, 1);
	assert.equal(cached.calls, 1);
	assert.equal(refreshed.calls, 2);
	api.flushApiCache();
	assert.ok(localStorage.getItem("toolhub-api-cache:v1"));
});

test("targeted tool invalidation evicts detail, revisions, recent, and aggregate API cache entries", async () => {
	const calls = [];
	globalThis.fetch = async (url) => {
		calls.push(String(url));
		return { ok: true, json: async () => ({ seq: calls.length, url: String(url) }) };
	};
	const detail = await api.apiGet("/tools/my-tool/");
	const revisions = await api.apiGet("/tools/my-tool/revisions/", { page_size: "20" });
	const search = await api.apiGet("/search/tools/", { q: "my-tool" });
	const home = await api.apiGet("/ui/home/");
	const recent = await api.apiGet("/recent/", { page_size: "100" });
	const other = await api.apiGet("/tools/other-tool/");

	assert.equal(api.invalidateToolApiCache("my-tool"), 5);
	assert.notEqual(await api.apiGet("/tools/my-tool/"), detail);
	assert.notEqual(await api.apiGet("/tools/my-tool/revisions/", { page_size: "20" }), revisions);
	assert.notEqual(await api.apiGet("/search/tools/", { q: "my-tool" }), search);
	assert.notEqual(await api.apiGet("/ui/home/"), home);
	assert.notEqual(await api.apiGet("/recent/", { page_size: "100" }), recent);
	assert.equal(await api.apiGet("/tools/other-tool/"), other);
	assert.equal(calls.length, 11);
});

test("targeted list invalidation evicts list detail, list collection, and recent cache entries", async () => {
	const calls = [];
	globalThis.fetch = async (url) => {
		calls.push(String(url));
		return { ok: true, json: async () => ({ seq: calls.length, url: String(url) }) };
	};
	const detail = await api.apiGet("/lists/77/");
	const collection = await api.apiGet("/lists/", { page: "1" });
	const recent = await api.apiGet("/recent/");
	const other = await api.apiGet("/lists/88/");

	assert.equal(api.invalidateListApiCache(77), 3);
	assert.notEqual(await api.apiGet("/lists/77/"), detail);
	assert.notEqual(await api.apiGet("/lists/", { page: "1" }), collection);
	assert.notEqual(await api.apiGet("/recent/"), recent);
	assert.equal(await api.apiGet("/lists/88/"), other);
	assert.equal(calls.length, 7);
});

test("official write invalidation only runs for official successes", async () => {
	const calls = [];
	globalThis.fetch = async (url) => {
		calls.push(String(url));
		return { ok: true, json: async () => ({ seq: calls.length, url: String(url) }) };
	};
	const tool = await api.apiGet("/tools/official-tool/");
	recentOwnerCacheSet("official-tool", "Old Owner");
	assert.equal(
		api.invalidateApiCacheForOfficialWrite(
			"PUT",
			"/v1/write/tools/official-tool/",
			{},
			{ syncStatus: "local_fallback" }
		),
		0
	);
	assert.equal(await api.apiGet("/tools/official-tool/"), tool);
	assert.equal(recentOwnerCacheGet("official-tool"), "Old Owner");
	assert.equal(
		api.invalidateApiCacheForOfficialWrite(
			"POST",
			"/v1/write/tools/",
			{ name: "official-tool" },
			{ result: "official" }
		),
		1
	);
	assert.notEqual(await api.apiGet("/tools/official-tool/"), tool);
	assert.equal(recentOwnerCacheGet("official-tool"), undefined);
});

// ----------------------------------------------------------------- paginate
function pageFetch(pages) {
	// pages: map of page-number -> { results, next }
	return async (url) => {
		const m = /[&?]page=(\d+)/.exec(String(url));
		const page = m ? m[1] : "1";
		const body = pages[page] || { results: [], next: null };
		return { ok: true, json: async () => body };
	};
}

test("paginate walks pages, maps items, and sends page_size/page params", async () => {
	const seen = [];
	globalThis.fetch = async (url) => {
		seen.push(String(url));
		const m = /[&?]page=(\d+)/.exec(String(url));
		const page = m ? m[1] : "1";
		const body =
			page === "1"
				? { results: [{ name: "a" }, { name: "b" }], next: "?page=2" }
				: { results: [{ name: "c" }], next: null };
		return { ok: true, json: async () => body };
	};
	const out = await api.paginate("/pg-walk/", { q: "x" }, { pageSize: 25, map: (r) => r.name });
	assert.deepEqual(out, ["a", "b", "c"]);
	assert.ok(seen[0].includes("page_size=25"));
	assert.ok(seen[0].includes("page=1"));
	assert.ok(seen[0].includes("q=x"));
	assert.ok(seen[1].includes("page=2"));
});

test("paginate stops at maxPages even when next persists", async () => {
	let calls = 0;
	globalThis.fetch = async () => {
		calls += 1;
		return { ok: true, json: async () => ({ results: [{ name: "x" }], next: "?page=next" }) };
	};
	const out = await api.paginate("/pg-max/", {}, { maxPages: 3, map: (r) => r.name });
	assert.deepEqual(out, ["x", "x", "x"]);
	assert.equal(calls, 3);
});

test("paginate stops on an empty results page and never reaches later pages", async () => {
	globalThis.fetch = pageFetch({
		1: { results: [{ name: "a" }], next: "?page=2" },
		2: { results: [], next: "?page=3" },
		3: { results: [{ name: "c" }], next: null }
	});
	const out = await api.paginate("/pg-empty/", {}, { map: (r) => r.name });
	assert.deepEqual(out, ["a"]);
});

test("paginate stops when next is missing and tolerates a missing results field", async () => {
	globalThis.fetch = pageFetch({ 1: { results: [{ name: "a" }] } }); // no next
	assert.deepEqual(await api.paginate("/pg-nonext/", {}, { map: (r) => r.name }), ["a"]);

	globalThis.fetch = pageFetch({ 1: { next: null } }); // no results field
	assert.deepEqual(await api.paginate("/pg-noresults/", {}), []);
});

test("paginate breaks (returns what it has) when a page request errors", async () => {
	globalThis.fetch = async (url) => {
		if (/page=2/.test(String(url))) throw new Error("boom");
		return { ok: true, json: async () => ({ results: [{ name: "a" }], next: "?page=2" }) };
	};
	assert.deepEqual(await api.paginate("/pg-err/", {}, { map: (r) => r.name }), ["a"]);
});

// ----------------------------------------------------------------- normalizeTool / authors
test("normalizeTool reads a creation date from either spelling the catalog uses", () => {
	// Toolhub publishes `created_date`; the wiki lanes' toolinfo records use the
	// same key, and a record already normalized once carries `created`.
	assert.equal(
		api.normalizeTool({ name: "a", created_date: "2019-03-04T11:00:00Z" }).created,
		"2019-03-04T11:00:00Z"
	);
	assert.equal(api.normalizeTool({ name: "b", created: "2007-03-11T12:00:00Z" }).created, "2007-03-11T12:00:00Z");
	assert.equal(
		api.normalizeTool({ name: "c", created_date: "2019-03-04T11:00:00Z", created: "1999-01-01T00:00:00Z" }).created,
		"2019-03-04T11:00:00Z"
	);
});

test("normalizeTool fills compact defaults for a minimal record", () => {
	const o = api.normalizeTool({ name: "min" });
	assert.equal(o.name, "min");
	assert.equal(o.title, "min");
	assert.equal(o.description, "");
	assert.equal(o.url, "");
	assert.equal(o.icon, null);
	assert.equal(o.maintainer, "Unknown");
	assert.equal(o.origin, "crawler");
	assert.equal(o.deprecated, false);
	assert.equal(o.experimental, false);
	assert.equal(o.modified, null);
	assert.equal(o.created, null);
	for (const f of [
		"keywords",
		"authors",
		"authorObjs",
		"technologyUsed",
		"audiences",
		"tasks",
		"forWikis",
		"uiLanguages",
		"sponsor"
	]) {
		assert.deepEqual(o[f], [], `${f} should default to []`);
	}
	// firstUrl([]) === null for the doc/feedback fields (their pick fallback is []).
	assert.equal(o.userDocs, null);
	assert.equal(o.devDocs, null);
	assert.equal(o.feedback, null);
	assert.deepEqual(o.status, { level: "green", label: "Healthy" });
});

test("normalizeTool normalizes a single (non-array) author", () => {
	const str = api.normalizeTool({ name: "solo", author: "Solo Dev" });
	assert.deepEqual(str.authorObjs, [{ name: "Solo Dev", url: null, wikiUsername: null, developerUsername: null }]);
	const obj = api.normalizeTool({ name: "solo2", author: { name: "Obj Dev", url: "https://o.example" } });
	assert.deepEqual(obj.authorObjs, [
		{ name: "Obj Dev", url: "https://o.example", wikiUsername: null, developerUsername: null }
	]);
});

test("normalizeTool normalizes a heterogeneous author array via normalizeAuthorObj", () => {
	const o = api.normalizeTool({
		name: "auth",
		author: [
			"Ada",
			{ name: "Bob", url: "https://bob.example", wiki_username: "BobW", developer_username: "bobd" },
			{ name: "Cleo" },
			{ url: "https://nameless.example" }, // no name => dropped
			"", // empty string => dropped
			null // => dropped
		]
	});
	assert.deepEqual(o.authors, ["Ada", "Bob", "Cleo"]);
	assert.equal(o.authorObjs.length, 3);
	assert.deepEqual(o.authorObjs[0], { name: "Ada", url: null, wikiUsername: null, developerUsername: null });
	assert.deepEqual(o.authorObjs[1], {
		name: "Bob",
		url: "https://bob.example",
		wikiUsername: "BobW",
		developerUsername: "bobd"
	});
	assert.deepEqual(o.authorObjs[2], { name: "Cleo", url: null, wikiUsername: null, developerUsername: null });
	assert.equal(o.maintainer, "Ada");
});

// ----------------------------------------------------------------- overlays
test("applyToolOverlay merges edits, then annotations, and recomputes status", () => {
	demoStore.set(DEMO_KEYS.toolEdits, { T: { description: "edited", deprecated: true } });
	demoStore.set(DEMO_KEYS.toolAnnos, { T2: { subtitle: "anno" } });

	const edited = api.applyToolOverlay({ name: "T", description: "x", deprecated: false });
	assert.equal(edited.description, "edited");
	assert.equal(edited.deprecated, true);
	assert.equal(edited.edited, true);
	assert.deepEqual(edited.status, { level: "red", label: "Deprecated" });

	const annotated = api.applyToolOverlay({ name: "T2", subtitle: "x" });
	assert.equal(annotated.subtitle, "anno");
	assert.equal(annotated.annotated, true);

	const untouched = api.applyToolOverlay({ name: "none", deprecated: true });
	assert.equal(untouched.edited, undefined);
	assert.equal(untouched.annotated, undefined);
	assert.equal(untouched.status, undefined); // neither edit nor anno => status not set
});

test("applyToolOverlay cannot replace canonical Toolhub identity fields", () => {
	demoStore.set(DEMO_KEYS.toolEdits, {
		Live: { name: "local-shadow", origin: "api", description: "edited", deprecated: false }
	});
	const out = api.applyToolOverlay({ name: "Live", origin: "crawler", description: "official", deprecated: true });
	assert.equal(out.name, "Live");
	assert.equal(out.origin, "crawler");
	assert.equal(out.description, "edited");
	assert.equal(out.deprecated, false);
});

test("newToolBase builds a compact record with defaults or null for unknown names", () => {
	// rec omits keywords so the default [] is used (and asserted).
	session.setServerUser("Ada Lovelace");
	demoStore.set(DEMO_KEYS.toolNew, { NT: { title: "New", description: "d", url: "u" } });
	const o = api.newToolBase("NT");
	assert.equal(o.name, "NT");
	assert.equal(o.title, "New");
	assert.equal(o.maintainer, "Ada Lovelace");
	assert.equal(o.deprecated, false);
	assert.equal(o.experimental, false);
	assert.equal(o.origin, "api");
	assert.equal(typeof o.weeklyViews, "number");
	assert.deepEqual(o.status, { level: "green", label: "Healthy" });
	for (const f of ["keywords", "authors", "audiences", "tasks", "forWikis", "uiLanguages", "technologyUsed"]) {
		assert.deepEqual(o[f], [], `${f} should default to []`);
	}
	// a rec value overrides the default.
	demoStore.set(DEMO_KEYS.toolNew, { NT2: { title: "New2", description: "d", url: "u", keywords: ["k"] } });
	assert.deepEqual(api.newToolBase("NT2").keywords, ["k"]);
	assert.equal(api.newToolBase("absent"), null);
});

test("newToolBase keeps multi-skill metadata available to the tool page", () => {
	session.setServerUser("Ada Lovelace");
	demoStore.set(DEMO_KEYS.toolNew, {
		SK: {
			title: "Skills",
			toolType: "skills",
			skills: [
				{ name: "lookup", projects: ["enwiki"] },
				{ name: "summarize", projects: ["wikidatawiki"] }
			]
		}
	});

	const skillTool = api.newToolBase("SK");

	assert.deepEqual(skillTool.skillMetadata, [
		{ name: "lookup", projects: ["enwiki"] },
		{ name: "summarize", projects: ["wikidatawiki"] }
	]);
	assert.deepEqual(skillTool.catalogMetadata.skills, skillTool.skillMetadata);
});

test("normalizeTool applies the overlay even if legacy feature mode is disabled", () => {
	demoStore.set(DEMO_KEYS.toolEdits, { OV: { description: "overlaid" } });
	session.applyExp(false);
	const compatOff = api.normalizeTool({ name: "OV", description: "orig" });
	assert.equal(compatOff.edited, true);
	assert.equal(compatOff.description, "overlaid");
	session.applyExp(true);
	const on = api.normalizeTool({ name: "OV", description: "orig" });
	assert.equal(on.edited, true);
	assert.equal(on.description, "overlaid");
	session.applyExp(false);
});

// ----------------------------------------------------------------- getTool / getToolsByName
test("getTool returns the tool on success and null only on a true 404", async () => {
	let seenUrl;
	globalThis.fetch = async (url) => {
		seenUrl = url;
		if (/\/tools\/Gone\//.test(String(url))) return { ok: false, status: 404 };
		return { ok: true, json: async () => ({ name: "Good", title: "Good Tool" }) };
	};
	const good = await api.getTool("Good");
	assert.equal(good.name, "Good");
	assert.equal(good.title, "Good Tool");
	assert.equal(seenUrl, "/v1/catalog/tools/Good/");

	// A genuine 404 means the tool is absent → null (caller renders "not found").
	assert.equal(await api.getTool("Gone"), null);
});

test("getTool propagates a non-404 outage instead of masking it as not-found", async () => {
	// 500 is non-retryable, so it throws immediately (no backoff) as an ApiError.
	globalThis.fetch = async () => ({ ok: false, status: 500 });
	await assert.rejects(() => api.getTool("Flaky"), /API 500 /);
	// the error carries the status so callers can branch on it
	const err = await api.getTool("Flaky").then(
		() => null,
		(e) => e
	);
	assert.ok(err instanceof api.ApiError);
	assert.equal(err.name, "ApiError");
	assert.equal(err.status, 500);
});

test("getTool prefers live Toolhub data over signed-in local newToolBase", async () => {
	session.applyExp(true);
	session.setServerUser("Ada Lovelace");
	demoStore.set(DEMO_KEYS.toolNew, { NewOne: { title: "N", description: "d", url: "u" } });
	let calls = 0;
	globalThis.fetch = async () => {
		calls += 1;
		return { ok: true, json: async () => ({ name: "NewOne", title: "Official NewOne" }) };
	};
	const nt = await api.getTool("NewOne");
	assert.equal(nt.name, "NewOne");
	assert.equal(nt.title, "Official NewOne");
	assert.equal(nt.origin, "crawler");
	// One official record read plus one same-origin Evolved projection read.
	assert.equal(calls, 2);
	session.applyExp(false);
	session.setServerUser(null);
});

test("getTool uses signed-in local newToolBase only after upstream 404", async () => {
	session.applyExp(true);
	session.setServerUser("Ada Lovelace");
	demoStore.set(DEMO_KEYS.toolNew, { LocalOnly: { title: "Local", description: "d", url: "u" } });
	globalThis.fetch = async () => ({ ok: false, status: 404 });
	const nt = await api.getTool("LocalOnly");
	assert.equal(nt.name, "LocalOnly");
	assert.equal(nt.title, "Local");
	assert.equal(nt.origin, "api");
	session.applyExp(false);
	session.setServerUser(null);
});

test("getTool ignores newToolBase when not signed in (uses the live API path)", async () => {
	session.applyExp(false); // signedIn() === false
	demoStore.set(DEMO_KEYS.toolNew, { NewishOnly: { title: "t", description: "d", url: "u" } });
	globalThis.fetch = async () => ({ ok: true, json: async () => ({ name: "NewishOnly" }) });
	const t = await api.getTool("NewishOnly");
	// apiGet path => normalizeTool default origin "crawler"; newToolBase would give "api".
	assert.equal(t.origin, "crawler");
});

test("getToolsByName resolves each name and filters out failures", async () => {
	globalThis.fetch = async (url) => {
		// 500 is non-retryable → getTool("B") throws an ApiError instantly; the
		// batch must swallow that one (its own .catch) and keep A and C.
		if (/\/tools\/B\//.test(String(url))) return { ok: false, status: 500 };
		const m = /\/tools\/([^/]+)\//.exec(String(url));
		const name = m ? decodeURIComponent(m[1]) : "?";
		return { ok: true, json: async () => ({ name }) };
	};
	const out = await api.getToolsByName(["A", "B", "C"]);
	assert.deepEqual(
		out.map((t) => t.name),
		["A", "C"]
	);
	assert.deepEqual(await api.getToolsByName([]), []);
	// undefined uses the `names || []` fallback => empty (a non-empty fallback would fetch).
	assert.deepEqual(await api.getToolsByName(undefined), []);
});

// ----------------------------------------------------------------- normalizeList
test("normalizeList normalizes embedded tools and applies defaults", () => {
	const list = api.normalizeList({ id: "L", tools: [{ name: "a" }, { name: "b" }] });
	assert.equal(list.id, "L");
	assert.equal(list.title, "Untitled list");
	assert.equal(list.description, "");
	assert.equal(list.toolCount, 2);
	assert.equal(list.featured, false);
	assert.equal(list.tools[0].name, "a");

	const featured = api.normalizeList({ id: "L2", title: "T", description: "D", featured: true });
	assert.equal(featured.title, "T");
	assert.equal(featured.toolCount, 0);
	assert.equal(featured.featured, true);
});

test("paginate fetches pages 2..N concurrently when the endpoint reports a count", async () => {
	// Each page after the first stays open long enough to overlap. A serial walk
	// could never have more than one request in flight at a time.
	let inFlight = 0;
	let peak = 0;
	globalThis.fetch = async (url) => {
		const page = Number(/[&?]page=(\d+)/.exec(String(url))?.[1] || 1);
		inFlight += 1;
		peak = Math.max(peak, inFlight);
		if (page > 1) await new Promise((resolve) => setTimeout(resolve, 20));
		inFlight -= 1;
		return {
			ok: true,
			json: async () => ({ count: 10, results: [{ name: `p${page}` }], next: page < 5 ? "?next" : null })
		};
	};
	const out = await api.paginate("/pg-parallel/", {}, { pageSize: 2, map: (r) => r.name });

	assert.deepEqual(out, ["p1", "p2", "p3", "p4", "p5"]);
	assert.equal(peak, 4, `expected pages 2-5 concurrently, peak in-flight was ${peak}`);
});

test("paginate keeps the serial next-walk when no usable count is reported", async () => {
	const order = [];
	globalThis.fetch = async (url) => {
		const page = Number(/[&?]page=(\d+)/.exec(String(url))?.[1] || 1);
		order.push(page);
		return { ok: true, json: async () => ({ results: [{ name: `p${page}` }], next: page < 3 ? "?next" : null }) };
	};
	assert.deepEqual(await api.paginate("/pg-nocount/", {}, { map: (r) => r.name }), ["p1", "p2", "p3"]);
	assert.deepEqual(order, [1, 2, 3]);
});

test("paginate keeps earlier pages when one of the concurrent pages fails", async () => {
	globalThis.fetch = async (url) => {
		const page = Number(/[&?]page=(\d+)/.exec(String(url))?.[1] || 1);
		if (page === 2) throw new Error("boom");
		return { ok: true, json: async () => ({ count: 6, results: [{ name: `p${page}` }], next: "?next" }) };
	};
	// Page 2 is dropped; page 3 still contributes rather than being cut off by it.
	assert.deepEqual(await api.paginate("/pg-partial/", {}, { pageSize: 2, map: (r) => r.name }), ["p1", "p3"]);
});
