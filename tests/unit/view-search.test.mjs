// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import fs from "node:fs";
import { test, vi, beforeEach } from "vitest";
import { legacyToolCardSnapshot } from "./tool-card-snapshot.mjs";

const SCRATCH =
	"/private/tmp/claude-501/-Users-christophehenner-Downloads-Wikimedia-striker-toolhub-demo/bad07c6e-1967-4490-8d44-3fe4ee515e59/scratchpad";
const BAKE = process.env.BAKE === "1";

const h = vi.hoisted(() => ({
	apiGet: vi.fn(),
	paginate: vi.fn(),
	navigateTo: vi.fn(),
	backendGetJson: vi.fn(),
	cachedCanonicalTools: vi.fn(),
	// Mocked apiGet never populates the real cache, so the cold/warm signal the
	// local-first path reads has to be controllable here.
	apiCached: vi.fn(() => false)
}));

vi.mock("../../public_html/lib/core/api.js", async (orig) => {
	const actual = await orig();
	return {
		...actual,
		apiGet: h.apiGet,
		paginate: h.paginate,
		backendGetJson: h.backendGetJson,
		cachedCanonicalTools: h.cachedCanonicalTools,
		apiCached: h.apiCached
	};
});
vi.mock("../../public_html/lib/core/routing.js", async (orig) => {
	const actual = await orig();
	return { ...actual, navigateTo: h.navigateTo };
});
vi.mock("../../public_html/lib/core/i18n.js", async (orig) => {
	const actual = await orig();
	return {
		...actual,
		updatedTimeTag: (iso, cls) => `<u|${iso ?? ""}|${cls ?? ""}>`,
		timeTag: (iso, cls, text) => `<t|${iso ?? ""}|${cls ?? ""}|${text ?? ""}>`
	};
});

const { applyExp } = await import("../../public_html/lib/core/session.js");
const search = await import("../../public_html/views/search.js");

const S = {
	default: `
	<div class="container page">
		<h1 class="page__title">Browse tools</h1>
		<p><a href="/search?artifact_type=skill">Browse AI skills</a></p>
		<div class="browse">
			<aside class="facets" aria-label="Filters">
				<form data-facet-q role="search">
					<label for="facet-q" class="skip-label">Search tools, skills, and people</label>
					<input id="facet-q" class="facets__search" type="search" placeholder="Search tools, skills, and people" autocomplete="off" value="" />
				</form>
				<div class="facet-group"><h2 class="facet-group__title">Status</h2><label class="facet"><input type="checkbox" data-status="active" checked> <span>Active</span></label><label class="facet"><input type="checkbox" data-status="deprecated" checked> <span>Deprecated</span></label><label class="facet"><input type="checkbox" data-status="experimental" checked> <span>Experimental</span></label><label class="facet"><input type="checkbox" data-status="archived"> <span>Archived</span></label></div>
				<div data-facet-groups>
					<div class="facet-group"><h2 class="facet-group__title">Tool type</h2><label class="facet"><input type="checkbox" data-facet="tool_type" value="web app"> <span dir="auto">web app</span> <span class="facet__n">12</span></label></div>
				</div>
				<a class="btn btn--outline btn--md facets__reset" href="/search">Clear filters</a>
			</aside>
			<div class="browse__main">
				<div class="browse__bar">
					<span class="browse__count" aria-live="polite">Showing 1-2 of 2 tools</span>
					<span class="browse__controls">
						<label class="sort"><span class="skip-label">Results per page</span><select id="page-size"><option value="8">8 per page</option><option value="13">13 per page</option><option value="21">21 per page</option><option value="34">34 per page</option><option value="55">55 per page</option><option value="89">89 per page</option><option value="144">144 per page</option></select></label>
						<label class="sort"><span class="skip-label">Sort by</span><select id="sort"><option value="relevance">Most relevant</option><option value="recent">Recently updated</option><option value="name">Name (A–Z)</option><option value="complete">Most complete</option></select></label>
					</span>
				</div>
				<ul class="card-grid grid-tools" role="list"><li>
	<article class="tcard tcard--health-unknown" data-tool="alpha">
		<div class="tcard__topline"><span class="tcard__meta" dir="auto">Any wiki</span><span class="tcard__topmeta"><u|2026-01-01T00:00:00Z|tcard__when></span></div>
		<div class="tcard__head">
			<span class="avatar " style="background:var(--color-progressive)" aria-hidden="true">A</span>
			<div class="tcard__heading">
				<button class="tcard__title" type="button" data-tool="alpha" aria-label="Quick look: Alpha" style="appearance: none; border: 0; background: none; padding: 0; color: inherit; font-family: inherit; text-align: start; cursor: pointer;" dir="auto">Alpha</button>
				<div class="tcard__maint">by <span class="tcard__maint-name" title="Unknown, maintainer not confirmed yet" aria-label="Unknown, maintainer not confirmed yet"><span class="tcard__maint-text" dir="auto">Unknown</span></span></div>
			</div>
		</div>
		<p class="tcard__desc"></p>
		<div class="tcard__tags"><span class="tag" data-q="a" dir="auto">a</span></div>
		<div class="tcard__signals"><div class="tcard__signal-row tcard__signal-row--metrics"><span class="signal" title="Listing 1 of 9 fields complete
Missing: Description
Missing: Tool URL
Missing: Source repository
Missing: License
Done: Keywords
Missing: Audience or task tagged
Missing: Documentation
Missing: Icon
Missing: Issue tracker or feedback" aria-label="Listing 1 of 9 fields complete
Missing: Description
Missing: Tool URL
Missing: Source repository
Missing: License
Done: Keywords
Missing: Audience or task tagged
Missing: Documentation
Missing: Icon
Missing: Issue tracker or feedback"><span class="meter" aria-hidden="true"><span class="meter__fill" style="width:11%"></span></span>1/9</span><span class="tcard__health-dash" title="Health score unknown" aria-label="Health score unknown">—</span></div></div>
	</article></li><li>
	<article class="tcard tcard--health-unknown" data-tool="bravo">
		<div class="tcard__topline"><span class="tcard__meta" dir="auto">Any wiki</span><span class="tcard__topmeta"><u|2026-01-01T00:00:00Z|tcard__when></span></div>
		<div class="tcard__head">
			<span class="avatar " style="background:var(--color-progressive)" aria-hidden="true">B</span>
			<div class="tcard__heading">
				<button class="tcard__title" type="button" data-tool="bravo" aria-label="Quick look: Bravo" style="appearance: none; border: 0; background: none; padding: 0; color: inherit; font-family: inherit; text-align: start; cursor: pointer;" dir="auto">Bravo</button>
				<div class="tcard__maint">by <span class="tcard__maint-name" title="Unknown, maintainer not confirmed yet" aria-label="Unknown, maintainer not confirmed yet"><span class="tcard__maint-text" dir="auto">Unknown</span></span></div>
			</div>
		</div>
		<p class="tcard__desc"></p>
		<div class="tcard__tags"></div>
		<div class="tcard__signals"><div class="tcard__signal-row tcard__signal-row--metrics"><span class="signal" title="Listing 0 of 9 fields complete
Missing: Description
Missing: Tool URL
Missing: Source repository
Missing: License
Missing: Keywords
Missing: Audience or task tagged
Missing: Documentation
Missing: Icon
Missing: Issue tracker or feedback" aria-label="Listing 0 of 9 fields complete
Missing: Description
Missing: Tool URL
Missing: Source repository
Missing: License
Missing: Keywords
Missing: Audience or task tagged
Missing: Documentation
Missing: Icon
Missing: Issue tracker or feedback"><span class="meter" aria-hidden="true"><span class="meter__fill" style="width:0%"></span></span>0/9</span><span class="tcard__health-dash" title="Health score unknown" aria-label="Health score unknown">—</span></div></div>
	</article></li></ul>
				<nav class="pager" aria-label="Pagination"></nav>
			</div>
		</div>
	</div>`,
	empty: `
	<div class="container page">
		<h1 class="page__title">Browse tools</h1>
		<p><a href="/search?artifact_type=skill">Browse AI skills</a></p>
		<div class="browse">
			<aside class="facets" aria-label="Filters">
				<form data-facet-q role="search">
					<label for="facet-q" class="skip-label">Search tools, skills, and people</label>
					<input id="facet-q" class="facets__search" type="search" placeholder="Search tools, skills, and people" autocomplete="off" value="" />
				</form>
				<div class="facet-group"><h2 class="facet-group__title">Status</h2><label class="facet"><input type="checkbox" data-status="active" checked> <span>Active</span></label><label class="facet"><input type="checkbox" data-status="deprecated" checked> <span>Deprecated</span></label><label class="facet"><input type="checkbox" data-status="experimental" checked> <span>Experimental</span></label><label class="facet"><input type="checkbox" data-status="archived"> <span>Archived</span></label></div>
				<div data-facet-groups>
					<p class="facet__empty">No filters available.</p>
				</div>
				<a class="btn btn--outline btn--md facets__reset" href="/search">Clear filters</a>
			</aside>
			<div class="browse__main">
				<div class="browse__bar">
					<span class="browse__count" aria-live="polite">0 tools</span>
					<span class="browse__controls">
						<label class="sort"><span class="skip-label">Results per page</span><select id="page-size"><option value="8">8 per page</option><option value="13">13 per page</option><option value="21">21 per page</option><option value="34">34 per page</option><option value="55">55 per page</option><option value="89">89 per page</option><option value="144">144 per page</option></select></label>
						<label class="sort"><span class="skip-label">Sort by</span><select id="sort"><option value="relevance">Most relevant</option><option value="recent">Recently updated</option><option value="name">Name (A–Z)</option><option value="complete">Most complete</option></select></label>
					</span>
				</div>
				<p class="empty">No tools match these filters.</p>
				<nav class="pager" aria-label="Pagination"></nav>
			</div>
		</div>
	</div>`,
	status: `
	<div class="container page">
		<h1 class="page__title">Browse tools</h1>
		<p><a href="/search?artifact_type=skill">Browse AI skills</a></p>
		<div class="browse">
			<aside class="facets" aria-label="Filters">
				<form data-facet-q role="search">
					<label for="facet-q" class="skip-label">Search tools, skills, and people</label>
					<input id="facet-q" class="facets__search" type="search" placeholder="Search tools, skills, and people" autocomplete="off" value="" />
				</form>
				<div class="facet-group"><h2 class="facet-group__title">Status</h2><label class="facet"><input type="checkbox" data-status="active"> <span>Active</span></label><label class="facet"><input type="checkbox" data-status="deprecated" checked> <span>Deprecated</span></label><label class="facet"><input type="checkbox" data-status="experimental"> <span>Experimental</span></label><label class="facet"><input type="checkbox" data-status="archived"> <span>Archived</span></label></div>
				<div data-facet-groups>
					<div class="facet-group"><h2 class="facet-group__title">Tool type</h2><label class="facet"><input type="checkbox" data-facet="tool_type" value="web app"> <span dir="auto">web app</span> <span class="facet__n">12</span></label></div>
				</div>
				<a class="btn btn--outline btn--md facets__reset" href="/search">Clear filters</a>
			</aside>
			<div class="browse__main">
				<div class="browse__bar">
					<span class="browse__count" aria-live="polite">Showing 1-2 of 2 tools</span>
					<span class="browse__controls">
						<label class="sort"><span class="skip-label">Results per page</span><select id="page-size"><option value="8">8 per page</option><option value="13">13 per page</option><option value="21">21 per page</option><option value="34">34 per page</option><option value="55">55 per page</option><option value="89">89 per page</option><option value="144">144 per page</option></select></label>
						<label class="sort"><span class="skip-label">Sort by</span><select id="sort"><option value="relevance">Most relevant</option><option value="recent">Recently updated</option><option value="name">Name (A–Z)</option><option value="complete">Most complete</option></select></label>
					</span>
				</div>
				<ul class="card-grid grid-tools" role="list"><li>
	<article class="tcard tcard--health-unknown" data-tool="dep">
		<div class="tcard__topline"><span class="tcard__meta" dir="auto">Any wiki</span><span class="tcard__topmeta"><span class="tcard__flag status status--red"><span class="dot dot--red"></span>Deprecated</span><u|2026-01-01T00:00:00Z|tcard__when></span></div>
		<div class="tcard__head">
			<span class="avatar " style="background:var(--wmf-green-aaa)" aria-hidden="true">D</span>
			<div class="tcard__heading">
				<button class="tcard__title" type="button" data-tool="dep" aria-label="Quick look: Dep" style="appearance: none; border: 0; background: none; padding: 0; color: inherit; font-family: inherit; text-align: start; cursor: pointer;" dir="auto">Dep</button>
				<div class="tcard__maint">by <span class="tcard__maint-name" title="Unknown, maintainer not confirmed yet" aria-label="Unknown, maintainer not confirmed yet"><span class="tcard__maint-text" dir="auto">Unknown</span></span></div>
			</div>
		</div>
		<p class="tcard__desc"></p>
		<div class="tcard__tags"></div>
		<div class="tcard__signals"><div class="tcard__signal-row tcard__signal-row--metrics"><span class="signal" title="Listing 0 of 9 fields complete
Missing: Description
Missing: Tool URL
Missing: Source repository
Missing: License
Missing: Keywords
Missing: Audience or task tagged
Missing: Documentation
Missing: Icon
Missing: Issue tracker or feedback" aria-label="Listing 0 of 9 fields complete
Missing: Description
Missing: Tool URL
Missing: Source repository
Missing: License
Missing: Keywords
Missing: Audience or task tagged
Missing: Documentation
Missing: Icon
Missing: Issue tracker or feedback"><span class="meter" aria-hidden="true"><span class="meter__fill" style="width:0%"></span></span>0/9</span><span class="tcard__health-dash" title="Health score unknown" aria-label="Health score unknown">—</span></div></div>
	</article></li><li>
	<article class="tcard tcard--health-unknown" data-tool="plain">
		<div class="tcard__topline"><span class="tcard__meta" dir="auto">Any wiki</span><span class="tcard__topmeta"><u|2026-01-01T00:00:00Z|tcard__when></span></div>
		<div class="tcard__head">
			<span class="avatar " style="background:var(--wmf-blue-aaa)" aria-hidden="true">P</span>
			<div class="tcard__heading">
				<button class="tcard__title" type="button" data-tool="plain" aria-label="Quick look: Plain" style="appearance: none; border: 0; background: none; padding: 0; color: inherit; font-family: inherit; text-align: start; cursor: pointer;" dir="auto">Plain</button>
				<div class="tcard__maint">by <span class="tcard__maint-name" title="Unknown, maintainer not confirmed yet" aria-label="Unknown, maintainer not confirmed yet"><span class="tcard__maint-text" dir="auto">Unknown</span></span></div>
			</div>
		</div>
		<p class="tcard__desc"></p>
		<div class="tcard__tags"></div>
		<div class="tcard__signals"><div class="tcard__signal-row tcard__signal-row--metrics"><span class="signal" title="Listing 0 of 9 fields complete
Missing: Description
Missing: Tool URL
Missing: Source repository
Missing: License
Missing: Keywords
Missing: Audience or task tagged
Missing: Documentation
Missing: Icon
Missing: Issue tracker or feedback" aria-label="Listing 0 of 9 fields complete
Missing: Description
Missing: Tool URL
Missing: Source repository
Missing: License
Missing: Keywords
Missing: Audience or task tagged
Missing: Documentation
Missing: Icon
Missing: Issue tracker or feedback"><span class="meter" aria-hidden="true"><span class="meter__fill" style="width:0%"></span></span>0/9</span><span class="tcard__health-dash" title="Health score unknown" aria-label="Health score unknown">—</span></div></div>
	</article></li></ul>
				<nav class="pager" aria-label="Pagination"></nav>
			</div>
		</div>
	</div>`,
	status_none: `
	<div class="container page">
		<h1 class="page__title">Browse tools</h1>
		<p><a href="/search?artifact_type=skill">Browse AI skills</a></p>
		<div class="browse">
			<aside class="facets" aria-label="Filters">
				<form data-facet-q role="search">
					<label for="facet-q" class="skip-label">Search tools, skills, and people</label>
					<input id="facet-q" class="facets__search" type="search" placeholder="Search tools, skills, and people" autocomplete="off" value="" />
				</form>
				<div class="facet-group"><h2 class="facet-group__title">Status</h2><label class="facet"><input type="checkbox" data-status="active"> <span>Active</span></label><label class="facet"><input type="checkbox" data-status="deprecated"> <span>Deprecated</span></label><label class="facet"><input type="checkbox" data-status="experimental"> <span>Experimental</span></label><label class="facet"><input type="checkbox" data-status="archived"> <span>Archived</span></label></div>
				<div data-facet-groups>
					<div class="facet-group"><h2 class="facet-group__title">Tool type</h2><label class="facet"><input type="checkbox" data-facet="tool_type" value="web app"> <span dir="auto">web app</span> <span class="facet__n">12</span></label></div>
				</div>
				<a class="btn btn--outline btn--md facets__reset" href="/search">Clear filters</a>
			</aside>
			<div class="browse__main">
				<div class="browse__bar">
					<span class="browse__count" aria-live="polite">0 tools</span>
					<span class="browse__controls">
						<label class="sort"><span class="skip-label">Results per page</span><select id="page-size"><option value="8">8 per page</option><option value="13">13 per page</option><option value="21">21 per page</option><option value="34">34 per page</option><option value="55">55 per page</option><option value="89">89 per page</option><option value="144">144 per page</option></select></label>
						<label class="sort"><span class="skip-label">Sort by</span><select id="sort"><option value="relevance">Most relevant</option><option value="recent">Recently updated</option><option value="name">Name (A–Z)</option><option value="complete">Most complete</option></select></label>
					</span>
				</div>
				<p class="empty">No tools match these filters.</p>
				<nav class="pager" aria-label="Pagination"></nav>
			</div>
		</div>
	</div>`
};

function expect(name, actual) {
	const comparable = legacyToolCardSnapshot(actual);
	if (BAKE) {
		fs.writeFileSync(`${SCRATCH}/search__${name}.txt`, comparable);
		return;
	}
	assert.equal(comparable, S[name], name);
}

function rawTool(name, o = {}) {
	return {
		name,
		title: o.title ?? name,
		description: o.description ?? "",
		keywords: o.keywords ?? [],
		for_wikis: o.for_wikis ?? [],
		modified_date: o.modified_date ?? "2026-01-01T00:00:00Z",
		deprecated: o.deprecated ?? false,
		experimental: o.experimental ?? false,
		...o
	};
}

function cachedTool(name, o = {}) {
	return {
		name,
		title: o.title ?? name,
		description: o.description ?? "",
		keywords: o.keywords ?? [],
		maintainer: o.maintainer ?? "Cached maintainer",
		forWikis: o.forWikis ?? [],
		toolType: o.toolType ?? null,
		modified: o.modified ?? "2026-01-01T00:00:00Z",
		deprecated: o.deprecated ?? false,
		experimental: o.experimental ?? false,
		weeklyViews: 0,
		...o
	};
}

const FACETS = {
	_filter_tool_type: {
		tool_type: { meta: { param: "tool_type" }, buckets: [{ key: "web app", doc_count: 12 }] }
	}
};

function setUrl(qs) {
	window.history.replaceState(null, "", qs ? `/search?${qs}` : "/search");
}

beforeEach(() => {
	localStorage.clear();
	applyExp(false);
	document.body.innerHTML = "";
	h.apiGet.mockReset();
	h.paginate.mockReset();
	h.navigateTo.mockReset();
	h.backendGetJson.mockReset();
	h.cachedCanonicalTools.mockReset();
	h.apiCached.mockReset();
	h.paginate.mockResolvedValue([]);
	h.backendGetJson.mockRejectedValue(new Error("backend offline")); // default: no local strip
	h.cachedCanonicalTools.mockImplementation(async (options = {}) =>
		(options.names || []).map((name) => cachedTool(name, { title: name }))
	);
	// Default to a warm live cache so existing tests exercise the live path;
	// the local-first tests opt in by leaving the canonical cache populated.
	h.apiCached.mockReturnValue(true);
	search.resetLocalFirstStateForTests();
	setUrl("");
});

test("search default (no query, populated results)", async () => {
	setUrl("");
	h.apiGet.mockResolvedValue({
		results: [rawTool("alpha", { title: "Alpha", keywords: ["a"] }), rawTool("bravo", { title: "Bravo" })],
		count: 2,
		facets: FACETS
	});
	const r = await search.viewSearch();
	assert.equal(r.title, "Browse tools — Toolhub");
	expect("default", r.html);
});

const skillArtifact = {
	name: "lookup",
	description: "Find tools <safely>",
	tool_names: ["related-tool"],
	evolved: {
		artifact_type: "skill",
		artifact_id: "skill:example/lookup",
		source: { id: "example", repository: "https://example.test/skills" },
		revision: "a".repeat(40),
		content_sha256: "b".repeat(64),
		skill: {
			root: "skills/lookup",
			frontmatter: { license: "MIT", compatibility: "MCP" },
			resources: [{ uri: "skill://example/lookup/SKILL.md" }]
		},
		mcp: { resource_uri: "skill://example/lookup/SKILL.md" }
	}
};

test("browse skills searches independently, preserves search and pagination, and links to the stable ID", async () => {
	setUrl("artifact_type=skill&q=lookup&page=2");
	h.backendGetJson.mockResolvedValue({ count: 60, next: "next", previous: "previous", results: [skillArtifact] });
	const result = await search.viewSearch();
	assert.equal(h.backendGetJson.mock.calls[0][0], "/v1/catalog/artifacts/?artifact_type=skill&q=lookup&page=2");
	assert.equal(h.apiGet.mock.calls.length, 0);
	assert.match(result.html, /<h1 class="page__title">Browse AI skills<\/h1>/);
	assert.ok(
		result.html.includes('href="/search?artifact_type=skill&amp;q=lookup&amp;artifact_id=skill%3Aexample%2Flookup"')
	);
	assert.match(result.html, /Find tools &lt;safely&gt;/);
	assert.match(result.html, /<input type="hidden" name="artifact_type" value="skill">/);
	assert.deepEqual(
		[...result.html.matchAll(/<a class="pager__btn" href="([^"]+)"/g)].map(([, href]) => href),
		["/search?artifact_type=skill&amp;q=lookup", "/search?artifact_type=skill&amp;q=lookup&amp;page=3"]
	);
});

test("skills detail shows the approved snapshot and related tool, then handles withdrawal", async () => {
	setUrl("artifact_type=skill&artifact_id=skill%3Aexample%2Flookup");
	h.backendGetJson.mockResolvedValueOnce(skillArtifact).mockResolvedValueOnce(null);
	const result = await search.viewSearch();
	assert.equal(h.backendGetJson.mock.calls[0][0], "/v1/catalog/artifacts/skill%3Aexample%2Flookup/");
	assert.match(result.html, /<h1 class="page__title" dir="auto">lookup<\/h1>/);
	assert.ok(result.html.includes('<a href="/tools/related-tool">'));
	assert.ok(result.html.includes('<a href="https://example.test/skills">'));
	assert.match(result.html, /Approved/);
	assert.match(result.html, /skill:\/\/example\/lookup\/SKILL.md/);
	assert.match(result.html, /a{40}/);
	assert.match(result.html, /b{64}/);
	const unavailable = await search.viewSearch();
	assert.match(unavailable.html, /Skill snapshot unavailable/);
});

test("skills browse distinguishes an empty catalog from a failed read", async () => {
	setUrl("artifact_type=skill");
	h.backendGetJson.mockResolvedValueOnce({ count: 0, results: [] }).mockResolvedValueOnce(null);
	const empty = await search.viewSearch();
	assert.match(empty.html, /No skills match this search/);
	await assert.rejects(search.viewSearch(), /Could not load the skills catalog/);
});

test("search ignores removed popularity sort and renders normal cards", async () => {
	setUrl("q=maps&sort=views&page=2&page_size=13");
	h.apiGet.mockResolvedValue({
		results: [
			rawTool("alpha", { title: "Alpha", keywords: ["maps"] }),
			rawTool("bravo", { title: "Bravo", keywords: ["maps"] })
		],
		count: 50,
		facets: FACETS
	});
	const r = await search.viewSearch();
	assert.equal(r.title, "“maps” — Toolhub");
	assert.match(r.html, /href="\/search\?artifact_type=skill&amp;q=maps">Browse AI skills/);
	assert.ok(r.html.includes('<option value="relevance">Most relevant</option>'));
	assert.ok(!r.html.includes('<option value="views">Popular this week</option>'));
	assert.ok(!r.html.includes("views experimental"));
	assert.ok(!r.html.includes("tcard--popular"));
});

test("search status filter: the ticked kinds are named to the API, not applied here", async () => {
	// The rows below are what the server returns for `status=deprecated`; the view
	// renders them as given. Nothing is dropped after the response, which is why
	// the count line under this snapshot is a plain range with no caveat.
	setUrl("status=deprecated");
	h.apiGet.mockResolvedValue({
		results: [rawTool("dep", { title: "Dep", deprecated: true }), rawTool("plain", { title: "Plain" })],
		count: 2,
		facets: FACETS
	});
	const r = await search.viewSearch();
	assert.equal(paramsFor("/search/tools/").get("status"), "deprecated");
	expect("status", r.html);
});

test("search status filter: clearing every box asks for nothing and says so", async () => {
	setUrl("status=");
	h.apiGet.mockResolvedValue({ results: [], count: 0, facets: FACETS });
	const r = await search.viewSearch();
	// An empty `status` is a real answer and has to reach the API as one: dropping
	// it would read as "absent", which the server takes for every kind.
	assert.equal(paramsFor("/search/tools/").get("status"), "");
	expect("status_none", r.html);
});

test("search empty results, no facets (response is {} → exercises `data.results || []`)", async () => {
	setUrl("");
	h.apiGet.mockResolvedValue({});
	const r = await search.viewSearch();
	expect("empty", r.html);
});

test("search trusts the canonical replica page without a redundant verification request", async () => {
	setUrl("q=Bryan+Davis");
	h.apiGet.mockImplementation(async (path) => {
		if (path === "/search/facets/") return { facets: {} };
		return {
			results: [rawTool("active-tool", { title: "Active" })],
			count: 1,
			canonical: true,
			facets: {}
		};
	});

	const result = await search.viewSearch();

	assert.ok(result.html.includes('data-tool="active-tool"'));
	assert.ok(result.html.includes("Showing 1-1 of 1 tool"));
	assert.equal(h.cachedCanonicalTools.mock.calls.length, 0);
	const [, params] = h.apiGet.mock.calls.find(([path]) => path === "/search/tools/");
	assert.equal(params.get("include_facets"), "false");
	assert.equal(params.get("view"), "card");
});

test("search renders the paginated local replica response directly", async () => {
	setUrl("q=cite");
	h.apiGet.mockResolvedValue({ results: [rawTool("local-cite", { title: "Local Cite" })], count: 1, facets: FACETS });
	h.cachedCanonicalTools.mockResolvedValue([cachedTool("local-cite", { title: "Local Cite" })]);

	const result = await search.viewSearch();
	assert.ok(result.html.includes('data-tool="local-cite"'));
	assert.ok(!result.html.includes("while Toolhub loads"));
});

test("cold facets never block the first card paint and hydrate after mount", async () => {
	h.apiCached.mockReturnValue(false);
	let resolveFacets;
	h.apiGet.mockImplementation((path) => {
		if (path === "/search/facets/") {
			return new Promise((resolve) => {
				resolveFacets = resolve;
			});
		}
		return Promise.resolve({ results: [rawTool("fast-card", { title: "Fast card" })], count: 1 });
	});

	const result = await search.viewSearch();
	assert.ok(result.html.includes('data-tool="fast-card"'));
	assert.ok(result.html.includes("Loading filters…"));
	document.body.innerHTML = result.html;
	result.mount();
	resolveFacets({ facets: FACETS });
	await Promise.resolve();
	await Promise.resolve();

	assert.ok(document.querySelector("[data-facet-groups]").textContent.includes("Tool type"));
	assert.equal(document.querySelector("[data-facet-groups]").hasAttribute("aria-busy"), false);
});

test("search falls back to the last canonical generation when the local query fails", async () => {
	setUrl("q=cite");
	h.apiGet.mockRejectedValue(new Error("down"));
	h.cachedCanonicalTools.mockResolvedValue([cachedTool("cached-cite", { title: "Cached Cite" })]);

	const result = await search.viewSearch();
	assert.deepEqual(h.cachedCanonicalTools.mock.calls[0], [
		{ q: "cite", limit: 21, includeArchived: false, statuses: null }
	]);
	assert.ok(result.html.includes("showing the last published catalog generation"));
	assert.ok(result.html.includes('data-tool="cached-cite"'));
});

test("the fallback honours the Status filter instead of widening past the live page", async () => {
	// The fallback runs precisely when the reader cannot see that anything went
	// wrong with their filters, so it has to ask for the same population the
	// failed request asked for. Ticking Archived is the only thing that widens it.
	setUrl("q=cite");
	h.apiGet.mockRejectedValue(new Error("down"));
	h.cachedCanonicalTools.mockResolvedValue([cachedTool("cached-cite", { title: "Cached Cite" })]);
	await search.viewSearch();
	assert.equal(h.cachedCanonicalTools.mock.calls[0][0].includeArchived, false);

	h.cachedCanonicalTools.mockClear();
	setUrl("q=cite&status=archived");
	await search.viewSearch();
	assert.equal(h.cachedCanonicalTools.mock.calls[0][0].includeArchived, true);
});

test("the fallback carries the other Status boxes too, and omits an untouched set", async () => {
	// Same rule as the live request: null means "the caller never asked", which
	// the API reads as every kind. Sending the default back would be harmless
	// here but would put the two paths on different rules.
	setUrl("q=cite");
	h.apiGet.mockRejectedValue(new Error("down"));
	h.cachedCanonicalTools.mockResolvedValue([cachedTool("cached-cite", { title: "Cached Cite" })]);
	await search.viewSearch();
	assert.equal(h.cachedCanonicalTools.mock.calls[0][0].statuses, null);

	h.cachedCanonicalTools.mockClear();
	setUrl("q=cite&status=active");
	await search.viewSearch();
	assert.deepEqual(h.cachedCanonicalTools.mock.calls[0][0].statuses, ["active"]);
});

test("an unreadable cache surfaces the live failure instead of an empty result page", async () => {
	// The fallback's own catch exists so a broken cache cannot mask an outage.
	// With nothing left to show, the original live error has to reach the
	// caller: swallowing it would render a convincing, and wrong, "no tools
	// match" page over a backend that is simply down.
	setUrl("q=cite&artifact_type=tool");
	h.apiGet.mockRejectedValue(new Error("down"));
	h.cachedCanonicalTools.mockRejectedValue(new Error("cache unreadable"));

	await assert.rejects(search.viewSearch(), { message: "down" });
});

test("search sort=complete orders by completeness with title tiebreak", async () => {
	setUrl("sort=complete");
	h.apiGet.mockResolvedValue({
		results: [
			// zeta and alpha both fully empty (completeness tie) → title tiebreak alpha before zeta
			rawTool("zeta", { title: "Zeta" }),
			rawTool("alpha", { title: "Alpha" }),
			// rich has more complete fields → leads
			rawTool("rich", {
				title: "Rich",
				description: "A sufficiently long description well over thirty characters in length.",
				url: "https://x.example",
				repository: "https://r.example",
				license: "MIT",
				keywords: ["k"]
			})
		],
		count: 3,
		facets: FACETS
	});
	const r = await search.viewSearch();
	const order = [...r.html.matchAll(/<article class="tcard[^"]*" data-tool="([^"]+)"/g)].map((m) => m[1]);
	assert.deepEqual(order, ["rich", "alpha", "zeta"]);
});

/* ---- sort resolution branches ---- */

async function sortValueFor(qs) {
	setUrl(qs);
	h.apiGet.mockResolvedValue({ results: [], count: 0, facets: {} });
	const r = await search.viewSearch();
	document.body.innerHTML = r.html;
	r.mount();
	return document.querySelector("#sort").value;
}

test("ordering=-modified_date maps to recent", async () =>
	assert.equal(await sortValueFor("ordering=-modified_date"), "recent"));
test("ordering=name maps to name", async () => assert.equal(await sortValueFor("ordering=name"), "name"));
test("ordering=-score maps to relevance", async () => assert.equal(await sortValueFor("ordering=-score"), "relevance"));
test("unknown ordering falls back to default relevance", async () =>
	assert.equal(await sortValueFor("ordering=zzz"), "relevance"));
test("default sort is relevance", async () => assert.equal(await sortValueFor(""), "relevance"));
test("disallowed sort (views) falls back to relevance", async () =>
	assert.equal(await sortValueFor("sort=views"), "relevance"));
test("page_size invalid falls back to default", async () => {
	applyExp(false);
	setUrl("page_size=999");
	h.apiGet.mockResolvedValue({ results: [], count: 0, facets: {} });
	const r = await search.viewSearch();
	document.body.innerHTML = r.html;
	r.mount();
	assert.equal(document.querySelector("#page-size").value, "21");
});

/* ---- mount() behaviours ---- */

async function mountSearch(qs, data, exp = false) {
	applyExp(exp);
	setUrl(qs);
	h.apiGet.mockResolvedValue(data || { results: [rawTool("alpha", { title: "Alpha" })], count: 1, facets: FACETS });
	const r = await search.viewSearch();
	document.body.innerHTML = r.html;
	r.mount();
	return r;
}

test("mount: sort change navigates with sort param", async () => {
	await mountSearch("");
	const sortEl = document.querySelector("#sort");
	sortEl.value = "name";
	sortEl.dispatchEvent(new Event("change", { bubbles: true }));
	assert.deepEqual(h.navigateTo.mock.calls.at(-1), ["/search?sort=name"]);
});

test("mount: default sort is omitted from the URL", async () => {
	await mountSearch("");
	const sortEl = document.querySelector("#sort");
	sortEl.value = "relevance";
	sortEl.dispatchEvent(new Event("change", { bubbles: true }));
	assert.deepEqual(h.navigateTo.mock.calls.at(-1), ["/search"]);
});

test("mount: page-size change adds page_size unless default", async () => {
	await mountSearch("");
	const ps = document.querySelector("#page-size");
	ps.value = "55";
	ps.dispatchEvent(new Event("change", { bubbles: true }));
	assert.deepEqual(h.navigateTo.mock.calls.at(-1), ["/search?page_size=55"]);
});

test("mount: facet-q submit sets q", async () => {
	await mountSearch("");
	document.querySelector("#facet-q").value = "  bots ";
	document.querySelector("[data-facet-q]").dispatchEvent(new Event("submit", { cancelable: true }));
	assert.deepEqual(h.navigateTo.mock.calls.at(-1), ["/search?q=bots"]);
});

test("mount: unticking a status navigates with the remaining ones plus the facet", async () => {
	await mountSearch("");
	const facet = document.querySelector("input[type=checkbox][data-facet]");
	facet.checked = true;
	// Deprecated ships ticked, so removing it is what departs from the default.
	document.querySelector('input[type=checkbox][data-status="deprecated"]').checked = false;
	document.querySelector(".facets").dispatchEvent(new Event("change", { bubbles: true }));
	const url = h.navigateTo.mock.calls.at(-1)[0];
	assert.ok(url.includes("tool_type=web+app"), url);
	assert.ok(url.includes("status=active%2Cexperimental"), url);
	assert.ok(!url.includes("deprecated"), url);
});

test("mount: pager click navigates with page", async () => {
	await mountSearch("", { results: [rawTool("a", { title: "A" })], count: 200, facets: FACETS });
	document
		.querySelector('.pager [data-page="2"]')
		.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
	assert.deepEqual(h.navigateTo.mock.calls.at(-1), ["/search?page=2"]);
});

test("mount: clicking pager gap/non-button does nothing", async () => {
	await mountSearch("", { results: [rawTool("a", { title: "A" })], count: 200, facets: FACETS });
	h.navigateTo.mockReset();
	document.querySelector(".pager").dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
	assert.equal(h.navigateTo.mock.calls.length, 0);
});

test("attachEndorsements is awaited (apiGet called once for results)", async () => {
	await mountSearch("");
	assert.ok(h.apiGet.mock.calls.some((c) => c[0] === "/search/tools/"));
});

/* ---- api param construction (mock captures the URLSearchParams) ---- */

async function apiParamsFor(qs) {
	setUrl(qs);
	let captured;
	h.apiGet.mockImplementation(async (path, params) => {
		if (path === "/search/tools/") captured = String(params);
		return { results: [], count: 0, facets: {} };
	});
	await search.viewSearch();
	return captured;
}

test("api params: default (no query) → relevance default with no ordering", async () => {
	assert.equal(await apiParamsFor(""), "page=1&page_size=21&include_facets=false&view=card");
});
test("api params: q + sort=name + paging", async () => {
	assert.equal(
		await apiParamsFor("q=maps&sort=name&page=3&page_size=13"),
		"q=maps&page=3&page_size=13&ordering=name&include_facets=false&view=card"
	);
});
test("api params: sort=complete → no ordering param", async () => {
	assert.equal(await apiParamsFor("sort=complete"), "page=1&page_size=21&include_facets=false&view=card");
});
test("api params: sort=recent stays allowed (ordering kept)", async () => {
	assert.equal(
		await apiParamsFor("sort=recent"),
		"page=1&page_size=21&ordering=-modified_date&include_facets=false&view=card"
	);
});
test("api params: sort=name stays allowed (ordering=name)", async () => {
	assert.equal(await apiParamsFor("sort=name"), "page=1&page_size=21&ordering=name&include_facets=false&view=card");
});
test("api params: only *__term filters are forwarded (others dropped)", async () => {
	assert.equal(
		await apiParamsFor("audiences__term=editor&extra=x"),
		"page=1&page_size=21&audiences__term=editor&include_facets=false&view=card"
	);
});

test("selected *__term marks the matching facet checkbox checked", async () => {
	setUrl("audiences__term=editor");
	h.apiGet.mockResolvedValue({
		results: [],
		count: 0,
		facets: {
			_filter_audiences: {
				audiences: { meta: { param: "audiences__term" }, buckets: [{ key: "editor", doc_count: 5 }] }
			}
		}
	});
	const r = await search.viewSearch();
	assert.ok(
		r.html.includes('<input type="checkbox" data-facet="audiences__term" value="editor" checked>'),
		"facet pre-checked from selected set"
	);
});

/* ---- count message variants (singular "tool" needs total === 1) ---- */

function countText(html) {
	return html.match(/<span class="browse__count" aria-live="polite">([\S\s]*?)<\/span>/)[1];
}

test("count: normal results, total 1 → singular", async () => {
	setUrl("");
	h.apiGet.mockResolvedValue({ results: [rawTool("a", { title: "A" })], count: 1, facets: {} });
	const r = await search.viewSearch();
	assert.equal(countText(r.html), "Showing 1-1 of 1 tool");
});
test("count: no results, total 1 → bare singular", async () => {
	setUrl("");
	h.apiGet.mockResolvedValue({ results: [], count: 1, facets: {} });
	const r = await search.viewSearch();
	assert.equal(countText(r.html), "1 tool");
});
test("count: a cleared status box narrows the total itself", async () => {
	setUrl("status=deprecated");
	h.apiGet.mockResolvedValue({ results: [rawTool("d", { title: "D", deprecated: true })], count: 1, facets: {} });
	const r = await search.viewSearch();
	// The API counted the population it filtered, so the range covers all of it
	// and there is no browser-side caveat left to print.
	assert.equal(countText(r.html), "Showing 1-1 of 1 tool");
});

test("status values are trimmed before validation", async () => {
	setUrl("status=%20deprecated%20"); // " deprecated " with surrounding spaces
	h.apiGet.mockResolvedValue({
		results: [rawTool("d", { title: "D", deprecated: true }), rawTool("e", { title: "E", experimental: true })],
		count: 2,
		facets: {}
	});
	await search.viewSearch();
	// Trimmed → "deprecated" is the only ticked box, and it is what the API is asked
	// for. Untrimmed it would match nothing and silently widen to every kind.
	assert.equal(paramsFor("/search/tools/").get("status"), "deprecated");
});

test("mount: exp-on sort=complete keeps complete selected in #sort", async () => {
	await mountSearch("sort=complete", { results: [], count: 0, facets: {} }, true);
	assert.equal(document.querySelector("#sort").value, "complete");
});

/* ---- archived tools are withheld unless asked for ---- */

function paramsFor(path) {
	const call = h.apiGet.mock.calls.find(([p]) => p === path);
	return call ? new URLSearchParams(call[1]) : null;
}

test("archived: excluded by default, and the box says so", async () => {
	setUrl("");
	h.apiGet.mockResolvedValue({ results: [rawTool("a", { title: "A" })], count: 1, facets: {} });
	const r = await search.viewSearch();
	// Absent rather than "0": the default is the server's, and sending it back
	// would make every plain search look like a deliberate choice in the logs.
	assert.equal(paramsFor("/search/tools/").get("include_archived"), null);
	assert.ok(
		r.html.includes('<input type="checkbox" data-status="archived"> <span>Archived</span>'),
		"archived offered and unticked"
	);
});

test("archived: ticking the box asks the API for them", async () => {
	setUrl("status=active,deprecated,experimental,archived");
	h.apiGet.mockResolvedValue({ results: [rawTool("a", { title: "A" })], count: 1, facets: {} });
	const r = await search.viewSearch();
	assert.equal(paramsFor("/search/tools/").get("include_archived"), "1");
	// The sidebar counts have to describe the same population as the page, or the
	// bucket totals promise results the list does not contain.
	assert.equal(paramsFor("/search/facets/").get("include_archived"), "1");
	assert.ok(r.html.includes('data-status="archived" checked'), "archived ticked");
});

test("archived: hiding them is done in SQL, so the counts stay exact", async () => {
	setUrl("");
	h.apiGet.mockResolvedValue({ results: [rawTool("a", { title: "A" })], count: 40, facets: {} });
	const r = await search.viewSearch();
	// No "filtered in your browser" caveat: nothing was dropped after paging.
	assert.ok(!r.html.includes("filtered in your browser"), "no client-side caveat by default");
	assert.equal(countText(r.html), "Showing 1-1 of 40 tools");
});

test("status: an empty parameter is every box cleared, not the default", async () => {
	setUrl("status=");
	h.apiGet.mockResolvedValue({ results: [], count: 0, facets: {} });
	await search.viewSearch();
	assert.equal(paramsFor("/search/tools/").get("status"), "");
	assert.equal(paramsFor("/search/tools/").get("include_archived"), null);
});

test("status: unknown tokens are discarded rather than trusted", async () => {
	setUrl("status=deprecated,banana");
	h.apiGet.mockResolvedValue({ results: [], count: 0, facets: {} });
	await search.viewSearch();
	assert.equal(paramsFor("/search/tools/").get("status"), "deprecated");
});

test("status: the untouched default is left out of the request entirely", async () => {
	setUrl("");
	h.apiGet.mockResolvedValue({ results: [], count: 0, facets: {} });
	await search.viewSearch();
	// Sending the full set back would narrow nothing while giving every plain
	// search its own query string, past the prewarmed one the cache is keyed on.
	assert.equal(paramsFor("/search/tools/").get("status"), null);
	assert.equal(paramsFor("/search/facets/").get("status"), null);
});

test("status: Active is resolved by the API, never guessed from the row", async () => {
	// There is no `active` flag in toolinfo. The box asks the server for the
	// complement of the other three, so all the view can do is name it.
	setUrl("status=active");
	h.apiGet.mockResolvedValue({ results: [], count: 0, facets: {} });
	const r = await search.viewSearch();
	assert.equal(paramsFor("/search/tools/").get("status"), "active");
	assert.equal(paramsFor("/search/facets/").get("status"), "active");
	assert.ok(r.html.includes('data-status="active" checked'), "active ticked");
	assert.ok(!r.html.includes('data-status="deprecated" checked'), "deprecated cleared");
});

test("mount: multiple statuses join with commas in the URL", async () => {
	await mountSearch("");
	// The three kinds ship ticked; adding Archived is what makes the set differ from
	// the default and so what puts it in the URL at all.
	document.querySelector('input[type=checkbox][data-status="archived"]').checked = true;
	document.querySelector(".facets").dispatchEvent(new Event("change", { bubbles: true }));
	// URLSearchParams encodes the comma → %2C; the join("",) mutant would drop the separator entirely.
	assert.deepEqual(h.navigateTo.mock.calls.at(-1), ["/search?status=active%2Cdeprecated%2Cexperimental%2Carchived"]);
});

test("mount: clicking the current page button does not add a page param", async () => {
	await mountSearch("", { results: [rawTool("a", { title: "A" })], count: 200, facets: FACETS });
	document
		.querySelector('.pager [data-page="1"]')
		.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
	assert.deepEqual(h.navigateTo.mock.calls.at(-1), ["/search"]);
});

/* ---- federated local strip (docs/PRODUCTION.md P5, phase 1) ------------- */

test("local strip: matching registered tools render above live results, deduped", async () => {
	setUrl("q=cite");
	h.apiGet.mockResolvedValue({ results: [rawTool("alpha", { title: "Alpha" })], count: 1, facets: {} });
	h.backendGetJson.mockResolvedValue({
		count: 2,
		results: [
			{ name: "alpha", title: "Echo of live", description: "d", url: "https://dupe.example" }, // deduped by name
			{ name: "local-cite", title: "Local Cite", description: "Cites things", url: "https://l.example" }
		]
	});
	const r = await search.viewSearch();
	assert.ok(h.backendGetJson.mock.calls.some((call) => call[0] === "/v1/search/tools/?q=cite"));
	assert.ok(r.html.includes("Registered on this site"), "strip heading renders");
	assert.ok(r.html.includes('data-tool="local-cite"'), "local tool card renders");
	// the live "alpha" card renders exactly once (strip deduped it)
	assert.equal(r.html.split('data-tool="alpha"').length - 1, 1, "alpha only in the live grid");
});

test("local strip: absent when the backend fails, has no matches, or page > 1", async () => {
	h.apiGet.mockResolvedValue({ results: [], count: 0, facets: {} });
	let r = await search.viewSearch(); // default mock rejects → strip suppressed
	assert.ok(!r.html.includes("Registered on this site"));
	h.backendGetJson.mockResolvedValue({ count: 0, results: [] });
	r = await search.viewSearch();
	assert.ok(!r.html.includes("Registered on this site"));
	h.backendGetJson.mockResolvedValue(null); // non-ok response body
	r = await search.viewSearch();
	assert.ok(!r.html.includes("Registered on this site"));
	setUrl("page=2");
	h.backendGetJson.mockClear(); // count only the page-2 render below
	h.backendGetJson.mockResolvedValue({
		count: 1,
		results: [{ name: "x", title: "X", description: "d", url: "https://x.example" }]
	});
	h.apiGet.mockResolvedValue({ results: [], count: 60, facets: {} });
	await search.viewSearch();
	assert.equal(h.backendGetJson.mock.calls.length, 0, "no local fetch beyond page 1");
});

test("global search keeps published AI skills visible when the tool index is down", async () => {
	setUrl("q=fuzaheado");
	h.apiGet.mockRejectedValue(new Error("tools offline"));
	h.backendGetJson.mockImplementation(async (path) =>
		path.startsWith("/v1/catalog/artifacts/")
			? { count: 50, suggested_author: "fuzheado", results: [skillArtifact] }
			: null
	);
	const result = await search.viewSearch();
	const rendered = new DOMParser().parseFromString(result.html, "text/html");
	assert.equal(rendered.querySelector("h1").textContent, "Search results");
	const section = rendered.querySelector('[aria-labelledby="search-skill-results"]');
	assert.ok(section.textContent.includes("lookup"));
	assert.equal(
		section.querySelector('a[href="/search?artifact_type=skill&q=fuzaheado"]').getAttribute("href"),
		"/search?artifact_type=skill&q=fuzaheado"
	);
	assert.ok(section.querySelector('a[href="/search?q=fuzheado"]'));
	assert.match(section.textContent, /50 skills/);
	assert.match(result.html, /Tool results could not be loaded/);
	assert.doesNotMatch(result.html, /No tools match/);
});

test("skill cards and detail credit the upstream name, GitHub spelling and verified local profile", async () => {
	const attributed = {
		...skillArtifact,
		evolved: {
			...skillArtifact.evolved,
			authors: [{ name: "Andrew <Lih>", display: "Andrew Lih", person_id: "public-id", github_login: "fuzheado" }]
		}
	};
	for (const url of ["artifact_type=skill", "artifact_type=skill&artifact_id=skill%3Aexample%2Flookup"]) {
		setUrl(url);
		h.backendGetJson.mockResolvedValue(
			url.includes("artifact_id") ? attributed : { count: 1, results: [attributed] }
		);
		const result = await search.viewSearch();
		const rendered = new DOMParser().parseFromString(result.html, "text/html");
		assert.equal(rendered.querySelector('a[href="/people/public-id"]').textContent, "Andrew <Lih>");
		assert.equal(rendered.querySelector('a[href="https://github.com/fuzheado"]').textContent, "@fuzheado");
	}
});

test("skills-only search rejects a tool payload and never requests canonical tools", async () => {
	setUrl("artifact_type=skill&q=pattypan");
	h.backendGetJson.mockResolvedValue({ count: 1, results: [rawTool("pattypan")] });
	await assert.rejects(search.viewSearch(), /Could not load the skills catalog/);
	assert.equal(h.apiGet.mock.calls.length, 0);
});

test("navigation preserves selected filters while facets load", async () => {
	setUrl("audiences__term=editor&q=wiki");
	h.apiCached.mockReturnValue(false);
	h.apiGet.mockImplementation((path) =>
		path === "/search/facets/" ? new Promise(() => {}) : Promise.resolve({ count: 0, results: [] })
	);
	const result = await search.viewSearch();
	document.body.innerHTML = `<aside class="facets"><form data-facet-q><input id="facet-q" value="wiki"></form>
		<input type="checkbox" data-status="active" checked><input type="checkbox" data-status="experimental" checked><input type="checkbox" data-status="deprecated" checked>
		<div data-facet-groups></div></aside><select id="sort"><option value="name">Name</option></select><select id="page-size"><option>21</option></select><nav class="pager"></nav>`;
	result.mount();
	document.querySelector("#sort").value = "name";
	document.querySelector("#sort").dispatchEvent(new Event("change"));
	assert.match(h.navigateTo.mock.calls.at(-1)[0], /audiences__term=editor/);
});
