// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import fs from "node:fs";
import { test, vi, beforeEach } from "vitest";

const SCRATCH =
	"/private/tmp/claude-501/-Users-christophehenner-Downloads-Wikimedia-striker-toolhub-demo/bad07c6e-1967-4490-8d44-3fe4ee515e59/scratchpad";
const BAKE = process.env.BAKE === "1";

const h = vi.hoisted(() => ({
	getTool: vi.fn(),
	isNewTool: vi.fn(),
	apiGet: vi.fn(),
	backendGetJson: vi.fn(),
	clearApiCache: vi.fn(),
	serverWrite: vi.fn(),
	officialWrite: vi.fn(),
	officialWriteAvailable: vi.fn(),
	navigateTo: vi.fn(),
	clearLocalToolDraft: vi.fn(),
	egoGraph: vi.fn(),
	listMemberships: vi.fn(),
	attachEvolvedSummaries: vi.fn(),
	getSimilarityIndex: vi.fn(),
	nearestNeighbors: vi.fn(),
	demoRevisionsFor: vi.fn(),
	forceGraph: vi.fn(),
	openQuickView: vi.fn()
}));

vi.mock("../../public_html/lib/core/api.js", async (orig) => {
	const actual = await orig();
	return {
		...actual,
		getTool: h.getTool,
		isNewTool: h.isNewTool,
		apiGet: h.apiGet,
		backendGetJson: h.backendGetJson,
		clearApiCache: h.clearApiCache
	};
});
vi.mock("../../public_html/lib/core/serversync.js", async (orig) => {
	const actual = await orig();
	return {
		...actual,
		serverWrite: h.serverWrite,
		officialWrite: h.officialWrite,
		officialWriteAvailable: h.officialWriteAvailable
	};
});
vi.mock("../../public_html/lib/core/routing.js", async (orig) => {
	const actual = await orig();
	return { ...actual, navigateTo: h.navigateTo };
});
vi.mock("../../public_html/lib/core/graph.js", async (orig) => {
	const actual = await orig();
	return { ...actual, egoGraph: h.egoGraph };
});
vi.mock("../../public_html/lib/core/signals.js", async (orig) => {
	const actual = await orig();
	return { ...actual, attachEvolvedSummaries: h.attachEvolvedSummaries, listMemberships: h.listMemberships };
});
vi.mock("../../public_html/lib/core/similarity.js", async (orig) => {
	const actual = await orig();
	return { ...actual, getSimilarityIndex: h.getSimilarityIndex, nearestNeighbors: h.nearestNeighbors };
});
vi.mock("../../public_html/lib/core/store.js", async (orig) => {
	const actual = await orig();
	return { ...actual, clearLocalToolDraft: h.clearLocalToolDraft, demoRevisionsFor: h.demoRevisionsFor };
});
vi.mock("../../public_html/lib/organisms/force-graph.js", async (orig) => {
	const actual = await orig();
	return { ...actual, forceGraph: h.forceGraph };
});
vi.mock("../../public_html/lib/organisms/quickview.js", async (orig) => {
	const actual = await orig();
	return { ...actual, openQuickView: h.openQuickView };
});
vi.mock("../../public_html/lib/core/i18n.js", async (orig) => {
	const actual = await orig();
	return {
		...actual,
		updatedTimeTag: (iso, cls) => `<u|${iso ?? ""}|${cls ?? ""}>`,
		relativeTime: () => "recently",
		timeTag: (iso, cls, text) => `<t|${iso ?? ""}|${cls ?? ""}|${text ?? ""}>`
	};
});

const { applyExp, setServerUser } = await import("../../public_html/lib/core/session.js");
const tool = await import("../../public_html/views/tool.js");
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
function hasExactMetadataUrl(html, expectedUrl) {
	const template = document.createElement("template");
	template.innerHTML = html;
	return [...template.content.querySelectorAll("pre.catalog-evidence__raw")].some((pre) => {
		try {
			const metadata = JSON.parse(pre.textContent || "");
			const alternates = Array.isArray(metadata) ? metadata : metadata?.url_alternates;
			return Array.isArray(alternates) && alternates.some((alternate) => alternate?.url === expectedUrl);
		} catch {
			return false;
		}
	});
}

async function mountedDetailHtml(view, name) {
	// Load the mock factories before the mount starts its scheduler.
	await Promise.all([
		import("../../public_html/lib/core/similarity.js"),
		import("../../public_html/lib/core/graph.js"),
		import("../../public_html/lib/organisms/force-graph.js"),
		import("../../public_html/lib/organisms/quickview.js")
	]);
	const originalIdleCallback = Object.getOwnPropertyDescriptor(window, "requestIdleCallback");
	const originalRequestAnimationFrame = window.requestAnimationFrame;
	const originalPath = window.location.pathname;
	window.requestIdleCallback = (callback) => {
		callback({ didTimeout: false, timeRemaining: () => 0 });
		return 0;
	};
	window.requestAnimationFrame = (callback) => {
		callback(performance.now());
		return 0;
	};
	try {
		window.history.replaceState({}, "", `/tools/${name}`);
		document.body.innerHTML = view.html;
		vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
		try {
			view.mount();
			vi.advanceTimersByTime(3000);
		} finally {
			vi.useRealTimers();
		}
		// The secondary panels load through chained dynamic imports. Let those
		// finish after restoring real timers before asserting on the mounted DOM.
		await vi.dynamicImportSettled();
		return document.body.innerHTML;
	} finally {
		window.history.replaceState({}, "", originalPath);
		if (originalIdleCallback) Object.defineProperty(window, "requestIdleCallback", originalIdleCallback);
		else delete window.requestIdleCallback;
		window.requestAnimationFrame = originalRequestAnimationFrame;
	}
}

const S = {
	deprecated: `
	<div class="container page">
		<a class="back" href="/search">← Back to tools</a>
		<header class="toolpage__head">
			<span class="avatar avatar--lg" style="background:var(--wmf-red-aaa)" aria-hidden="true">D</span>
			<div class="toolpage__id">
				<h1 class="toolpage__title" dir="auto">Deprecated Tool</h1>
				
				<div class="toolpage__by">by <span class="author-ref"><span dir="auto">Unknown</span></span></div>
				
				<div class="toolpage__notice">Replaced by <a href="/tools/replacement-tool" dir="auto">replacement-tool</a></div>
				<div class="toolpage__prov"><span class="exp-badge">Demo submission</span> <span class="exp-badge">Edited · demo</span> <span class="exp-badge">Community annotations · demo</span></div>
				<div class="toolpage__glance"><span class="glance" dir="auto">Any wiki</span></div>
				<div class="toolpage__row">
					<span class="status status--green"><span class="dot dot--green"></span>Healthy</span>
					
					
					<span class="signal toolpage__freshness"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M10 1a9 9 0 011 17.945V16.93A7.001 7.001 0 0010 3a7 7 0 00-4 12.743V13h2.001L8 18l-1 1H2v-2l2.346-.001A8.97 8.97 0 011 10a9 9 0 019-9"/><path d="M11 10h3.5v2H9V6h2z"/></svg>
		<time class="toolpage__when" datetime="2026-01-01T00:00:00.000Z" title="Toolhub catalog listing last modified: 2026-01-01T00:00:00.000Z" aria-label="Toolhub catalog listing last modified: 2026-01-01T00:00:00.000Z">Toolhub listing updated recently</time>
	</span>
					<span class="signal">Maintained</span>
					<!-- EXPERIMENTAL — operational health. Needs: an uptime/health-check service. -->
					<span class="status status--green experimental"><span class="dot dot--green"></span>Healthy</span>
					<!-- EXPERIMENTAL — popularity. Needs: usage/view tracking the API doesn't expose. -->
					<span class="views experimental"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M3 17h16v2H1V1h2z"/><path d="M19 5v10H5v-1l4.5-5.5 3 3.5L18 5z"/></svg> 100 views</span>
				</div>
			</div>
			<div class="toolpage__cta">
				
				<button class="favbtn favbtn--btn favbtn--lg" type="button" data-fav="dep" aria-pressed="false" aria-label="Save to favorites"><span class="favbtn__ic" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M12.744 6.793H18.5l.607 1.795-4.7 3.589 1.802 5.828-1.563 1.09L10 15.545l-4.646 3.55-1.563-1.09 1.8-5.828-4.698-3.59.607-1.794h5.756l1.789-5.788h1.91l1.79 5.788Z"/></svg></span><span class="favbtn__t">Save</span></button>
				<!-- EXPERIMENTAL — Save to a list. Needs: POST/PUT /api/lists/ (Lane B). -->
				<details class="savemenu">
		<summary class="btn btn--outline btn--lg"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="m13 18-1.707.707L8 15.414l-3.293 3.293L3 18V5h10z"/><path d="M17 15h-2V3H6V1h11z"/></svg> Save to a list</summary>
		<div class="savemenu__pop"><p class="savemenu__empty">No lists yet.</p><a class="savemenu__new" href="/lists/create"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M11.005 9H16v2h-4.995v5.005h-2V11H4V9h5.005V4.005h2z"/></svg> New list…</a></div>
	</details>
			</div>
		</header>

		<div class="toolpage__grid">
			<div class="toolpage__main">
				<!-- EXPERIMENTAL — screenshots/preview. Needs: a screenshot field in the
				     toolinfo schema + image storage (no per-tool data possible here). -->
				<div class="experimental shotstrip">
					<div class="shotstrip__copy">
						<span class="exp-badge shotstrip__badge">Screenshots · Evolved preview</span>
						<span class="shotstrip__note">Toolhub has no screenshot field yet; these frames are placeholders.</span>
					</div>
					<div class="shotstrip__frames" aria-hidden="true">
						<div class="shot shot--hero"><span class="avatar avatar--lg" style="background:var(--wmf-red-aaa)" aria-hidden="true">D</span></div>
						<div class="shot shot--split"><span></span><span></span></div>
						<div class="shot shot--stack"><span></span><span></span><span></span></div>
					</div>
				</div>

				<div class="prose"><em>No description provided.</em></div>
				<div class="tcard__tags toolpage__tags">—</div>

				<h2 class="toolpage__h2">Details</h2>
				<div class="detail__meta">
					<div><div class="meta__k">Type</div><div class="meta__v" dir="auto">—</div></div>
					<div><div class="meta__k">License</div><div class="meta__v" dir="auto">—</div></div>
					<div><div class="meta__k">Works on</div><div class="meta__v" dir="auto">Any wiki</div></div>
					<div><div class="meta__k">Interface languages</div><div class="meta__v" dir="auto">English (default)</div></div>
					<div><div class="meta__k">Technology</div><div class="meta__v" dir="auto">—</div></div>
					<div><div class="meta__k">Audiences</div><div class="meta__v" dir="auto">—</div></div>
				</div>

				<!-- EXPERIMENTAL — thanks. Needs: an authenticated appreciation event model with abuse controls. -->
				<div class="experimental thanks">
					<h2 class="toolpage__h2">Thanks <span class="exp-badge">Experimental</span></h2>
					<div class="thanks__agg">
						<span class="thanks__icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M11.039 3.656c2.158-2.332 5.937-2.179 7.893.318a4.99 4.99 0 01-.272 6.487L10.757 19H9.243L1.34 10.461a4.99 4.99 0 01-.272-6.487c1.956-2.497 5.735-2.65 7.893-.318L10 4.776z"/></svg></span>
						<span class="thanks__score">86</span>
						<span class="thanks__count">people thanked</span>
					</div>
					<button class="btn btn--outline btn--md" type="button" disabled>Thank maintainers</button>
				</div>

				
				
			</div>

			<aside class="toolpage__side">
				<div class="panel">
					<h2 class="panel__title">Get started</h2>
					<div class="toolpage__actions"><span class="meta__v">No links provided</span></div>
					<div class="toolpage__sub">
						<a href="/tools/dep/history">View history</a>
						<a href="/tools/dep/edit">Edit tool</a> <a href="/tools/dep/edit-annotations">Edit annotations</a>
					</div>
				</div>
				<div class="panel">
					<h2 class="panel__title">Maintainers</h2>
					<ul class="maint-list"><li><span class="avatar " style="background:var(--wmf-purple)" aria-hidden="true">U</span><span class="maint-list__name"><span class="author-ref"><span dir="auto">Unknown</span></span></span></li></ul>
				</div>
				<div class="panel">
					<h2 class="panel__title">Listing completeness</h2>
					<span class="signal" title="Listing 0 of 9 fields complete"><span class="meter" aria-hidden="true"><span class="meter__fill" style="width:0%"></span></span>0/9</span>
					<ul class="complete-list"><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>Description</span></li><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>Tool URL</span></li><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>Source repository</span></li><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>License</span></li><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>Keywords</span></li><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>Audience or task tagged</span></li><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>Documentation</span></li><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>Icon</span></li><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>Issue tracker or feedback</span></li></ul>
				</div>
				<!-- EXPERIMENTAL — usage stat. Needs: usage analytics the API doesn't expose. -->
				<div class="panel experimental">
					<h2 class="panel__title">Usage <span class="exp-badge">Experimental</span></h2>
					<p class="usage"><strong>4,115</strong> editors used this in the last 30 days</p>
				</div>
			</aside>
		</div>
	</div>`,
	full: `
	<div class="container page">
		<a class="back" href="/search">← Back to tools</a>
		<header class="toolpage__head">
			<span class="avatar avatar--lg" style="background:var(--wmf-green-aaa)" aria-hidden="true">F</span>
			<div class="toolpage__id">
				<h1 class="toolpage__title" dir="auto">Full Tool</h1>
				<p class="toolpage__subtitle" dir="auto">A subtitle</p>
				<div class="toolpage__by">by <span class="author-ref"><span dir="auto">Ada Lovelace</span><a class="author-ref__external" href="https://example.org/ada" target="_blank" rel="noopener nofollow" aria-label="External profile for Ada Lovelace"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M8 7H3v10h10v-5h2v7H1V5h7z"/><path d="M19.001 2 19 8h-2V4.415l-9 9L6.586 12l9-8.999L12 3V1h6.001z"/></svg></a></span><span class="toolpage__sep">, </span><span class="author-ref"><span dir="auto">Grace Hopper</span><a class="author-ref__external" href="https://meta.wikimedia.org/wiki/User:Grace" target="_blank" rel="noopener nofollow" aria-label="External profile for Grace Hopper"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M8 7H3v10h10v-5h2v7H1V5h7z"/><path d="M19.001 2 19 8h-2V4.415l-9 9L6.586 12l9-8.999L12 3V1h6.001z"/></svg></a></span></div>
				<div class="toolpage__sponsor"><span class="toolpage__label">Sponsor:</span> <span dir="auto">Wikimedia Foundation</span></div>
				
				<div class="toolpage__prov"><a class="glance toolpage__wikidata" href="https://www.wikidata.org/wiki/Q123" target="_blank" rel="noopener nofollow">Wikidata: <span dir="auto">Q123</span><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M8 7H3v10h10v-5h2v7H1V5h7z"/><path d="M19.001 2 19 8h-2V4.415l-9 9L6.586 12l9-8.999L12 3V1h6.001z"/></svg></a></div>
				<div class="toolpage__glance"><span class="glance" dir="auto">web app</span><span class="glance" dir="auto">GPL-3.0-or-later</span><span class="glance" dir="auto">commons.wikimedia.org</span><span class="glance">2 languages</span></div>
				<div class="toolpage__row">
					
					<span class="signal" title="Appears in 1 curated list"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M3 16H1v-2h2zm16 0H5v-2h14zM3 11H1V9h2zm16 0H5V9h14zM3 6H1V4h2zm16 0H5V4h14z"/></svg> In 1 list</span>
					
					<span class="signal toolpage__freshness"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M10 1a9 9 0 011 17.945V16.93A7.001 7.001 0 0010 3a7 7 0 00-4 12.743V13h2.001L8 18l-1 1H2v-2l2.346-.001A8.97 8.97 0 011 10a9 9 0 019-9"/><path d="M11 10h3.5v2H9V6h2z"/></svg>
		<time class="toolpage__when" datetime="2026-01-01T00:00:00.000Z" title="Toolhub catalog listing last modified: 2026-01-01T00:00:00.000Z" aria-label="Toolhub catalog listing last modified: 2026-01-01T00:00:00.000Z">Toolhub listing updated recently</time>
	</span>
					<span class="signal">Maintained</span>
					<!-- EXPERIMENTAL — operational health. Needs: an uptime/health-check service. -->
					<span class="status status--green experimental"><span class="dot dot--green"></span>Healthy</span>
					<!-- EXPERIMENTAL — popularity. Needs: usage/view tracking the API doesn't expose. -->
					<span class="views experimental"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M3 17h16v2H1V1h2z"/><path d="M19 5v10H5v-1l4.5-5.5 3 3.5L18 5z"/></svg> 100 views</span>
				</div>
			</div>
			<div class="toolpage__cta">
				<a class="btn btn--primary btn--lg" href="https://example.org/full" target="_blank" rel="noopener nofollow"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M8 7H3v10h10v-5h2v7H1V5h7z"/><path d="M19.001 2 19 8h-2V4.415l-9 9L6.586 12l9-8.999L12 3V1h6.001z"/></svg> Open tool</a>
				<button class="favbtn favbtn--btn favbtn--lg" type="button" data-fav="full" aria-pressed="false" aria-label="Save to favorites"><span class="favbtn__ic" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M12.744 6.793H18.5l.607 1.795-4.7 3.589 1.802 5.828-1.563 1.09L10 15.545l-4.646 3.55-1.563-1.09 1.8-5.828-4.698-3.59.607-1.794h5.756l1.789-5.788h1.91l1.79 5.788Z"/></svg></span><span class="favbtn__t">Save</span></button>
				<!-- EXPERIMENTAL — Save to a list. Needs: POST/PUT /api/lists/ (Lane B). -->
				<details class="savemenu">
		<summary class="btn btn--outline"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="m13 18-1.707.707L8 15.414l-3.293 3.293L3 18V5h10z"/><path d="M17 15h-2V3H6V1h11z"/></svg> Save to a list</summary>
		<div class="savemenu__pop"><p class="savemenu__empty">No lists yet.</p><a class="savemenu__new" href="/lists/create"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M11.005 9H16v2h-4.995v5.005h-2V11H4V9h5.005V4.005h2z"/></svg> New list…</a></div>
	</details>
			</div>
		</header>

		<div class="toolpage__grid">
			<div class="toolpage__main">
				<!-- EXPERIMENTAL — screenshots/preview. Needs: a screenshot field in the
				     toolinfo schema + image storage (no per-tool data possible here). -->
				<div class="experimental shotstrip">
					<div class="shotstrip__copy">
						<span class="exp-badge shotstrip__badge">Screenshots · Evolved preview</span>
						<span class="shotstrip__note">Toolhub has no screenshot field yet; these frames are placeholders.</span>
					</div>
					<div class="shotstrip__frames" aria-hidden="true">
						<div class="shot shot--hero"><span class="avatar avatar--lg" style="background:var(--wmf-green-aaa)" aria-hidden="true">F</span></div>
						<div class="shot shot--split"><span></span><span></span></div>
						<div class="shot shot--stack"><span></span><span></span><span></span></div>
					</div>
				</div>

				<div class="prose" dir="auto"><p>A <strong>bold</strong> description with enough length to render markdown here.</p></div>
				<div class="tcard__tags toolpage__tags"><a class="tag" href="/search?keywords__term=maps" dir="auto">maps</a><a class="tag" href="/search?keywords__term=commons" dir="auto">commons</a></div>

				<h2 class="toolpage__h2">Details</h2>
				<div class="detail__meta">
					<div><div class="meta__k">Type</div><div class="meta__v" dir="auto">web app</div></div>
					<div><div class="meta__k">License</div><div class="meta__v" dir="auto">GPL-3.0-or-later</div></div>
					<div><div class="meta__k">Works on</div><div class="meta__v" dir="auto">commons.wikimedia.org</div></div>
					<div><div class="meta__k">Interface languages</div><div class="meta__v" dir="auto">en, fr</div></div>
					<div><div class="meta__k">Technology</div><div class="meta__v" dir="auto">JavaScript, Python</div></div>
					<div><div class="meta__k">Audiences</div><div class="meta__v" dir="auto">editors</div></div>
				</div>

				<!-- EXPERIMENTAL — thanks. Needs: an authenticated appreciation event model with abuse controls. -->
				<div class="experimental thanks">
					<h2 class="toolpage__h2">Thanks <span class="exp-badge">Experimental</span></h2>
					<div class="thanks__agg">
						<span class="thanks__icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M11.039 3.656c2.158-2.332 5.937-2.179 7.893.318a4.99 4.99 0 01-.272 6.487L10.757 19H9.243L1.34 10.461a4.99 4.99 0 01-.272-6.487c1.956-2.497 5.735-2.65 7.893-.318L10 4.776z"/></svg></span>
						<span class="thanks__score">122</span>
						<span class="thanks__count">people thanked</span>
					</div>
					<button class="btn btn--outline btn--md" type="button" disabled>Thank maintainers</button>
				</div>

				<section class="related" aria-labelledby="related-title">
				<div class="section-head"><h2 id="related-title">Related tools</h2></div>
				<p class="related__subtitle">Overlapping function and scope, by shared metadata.</p>
				<div class="related__list">
		<article class="related__item" data-tool="rel-1">
			<span class="avatar " style="background:var(--wmf-red-aaa)" aria-hidden="true">R</span>
			<div class="related__body">
				<div class="related__titleline">
					<button class="related__title" type="button" data-tool="rel-1" aria-label="Quick look: Related One" style="appearance: none; border: 0; background: none; padding: 0; color: inherit; font-family: inherit; text-align: start; cursor: pointer;" dir="auto">Related One</button>
					
				</div>
				<div class="related__maint">by <span dir="auto">Maint R</span></div>
				<div class="related__chips"><span class="tag">maps</span><span class="tag">commons</span></div>
			</div>
		</article>
		<article class="related__item" data-tool="rel-2">
			<span class="avatar " style="background:var(--color-progressive-hover)" aria-hidden="true">R</span>
			<div class="related__body">
				<div class="related__titleline">
					<button class="related__title" type="button" data-tool="rel-2" aria-label="Quick look: Related Two" style="appearance: none; border: 0; background: none; padding: 0; color: inherit; font-family: inherit; text-align: start; cursor: pointer;" dir="auto">Related Two</button>
					<span class="related__status status status--red"><span class="dot dot--red"></span>Deprecated</span>
				</div>
				<div class="related__maint">by <span dir="auto">Unknown</span></div>
				
			</div>
		</article></div>
			</section>
				<section class="neighborhood" aria-labelledby="neighborhood-title">
				<div class="section-head"><h2 id="neighborhood-title">Neighborhood</h2></div>
				<div class="graph graph--ego"><div id="ego-canvas"></div></div>
				<p class="graph__caption">This tool and its nearest neighbors by metadata. Click a node to peek.</p>
			</section>
			</div>

			<aside class="toolpage__side">
				<div class="panel">
					<h2 class="panel__title">Get started</h2>
					<div class="toolpage__actions"><a class="btn btn--outline btn--md" href="https://example.org/full" target="_blank" rel="noopener nofollow"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M8 7H3v10h10v-5h2v7H1V5h7z"/><path d="M19.001 2 19 8h-2V4.415l-9 9L6.586 12l9-8.999L12 3V1h6.001z"/></svg> Open tool</a><a class="btn btn--outline btn--md" href="https://github.com/example/full" target="_blank" rel="noopener nofollow"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M8 7H3v10h10v-5h2v7H1V5h7z"/><path d="M19.001 2 19 8h-2V4.415l-9 9L6.586 12l9-8.999L12 3V1h6.001z"/></svg> Source code</a><a class="btn btn--outline btn--md" href="https://example.org/full/api" target="_blank" rel="noopener nofollow"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M8 7H3v10h10v-5h2v7H1V5h7z"/><path d="M19.001 2 19 8h-2V4.415l-9 9L6.586 12l9-8.999L12 3V1h6.001z"/></svg> API</a><a class="btn btn--outline btn--md" href="https://example.org/full/docs" target="_blank" rel="noopener nofollow"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M8 7H3v10h10v-5h2v7H1V5h7z"/><path d="M19.001 2 19 8h-2V4.415l-9 9L6.586 12l9-8.999L12 3V1h6.001z"/></svg> User docs</a><a class="btn btn--outline btn--md" href="https://example.org/full/dev" target="_blank" rel="noopener nofollow"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M8 7H3v10h10v-5h2v7H1V5h7z"/><path d="M19.001 2 19 8h-2V4.415l-9 9L6.586 12l9-8.999L12 3V1h6.001z"/></svg> Developer docs</a><a class="btn btn--outline btn--md" href="https://github.com/example/full/issues" target="_blank" rel="noopener nofollow"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M8 7H3v10h10v-5h2v7H1V5h7z"/><path d="M19.001 2 19 8h-2V4.415l-9 9L6.586 12l9-8.999L12 3V1h6.001z"/></svg> Report a bug</a><a class="btn btn--outline btn--md" href="https://example.org/full/feedback" target="_blank" rel="noopener nofollow"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M8 7H3v10h10v-5h2v7H1V5h7z"/><path d="M19.001 2 19 8h-2V4.415l-9 9L6.586 12l9-8.999L12 3V1h6.001z"/></svg> Give feedback</a><a class="btn btn--outline btn--md" href="https://translatewiki.net/full" target="_blank" rel="noopener nofollow"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M8 7H3v10h10v-5h2v7H1V5h7z"/><path d="M19.001 2 19 8h-2V4.415l-9 9L6.586 12l9-8.999L12 3V1h6.001z"/></svg> Translate</a></div>
					<div class="toolpage__sub">
						<a href="/tools/full/history">View history</a>
						<a href="/tools/full/edit">Edit tool</a> <a href="/tools/full/edit-annotations">Edit annotations</a>
					</div>
				</div>
				<div class="panel">
					<h2 class="panel__title">Maintainers</h2>
					<ul class="maint-list"><li><span class="avatar " style="background:var(--wmf-red-aaa)" aria-hidden="true">A</span><span class="maint-list__name"><span class="author-ref"><span dir="auto">Ada Lovelace</span><a class="author-ref__external" href="https://example.org/ada" target="_blank" rel="noopener nofollow" aria-label="External profile for Ada Lovelace"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M8 7H3v10h10v-5h2v7H1V5h7z"/><path d="M19.001 2 19 8h-2V4.415l-9 9L6.586 12l9-8.999L12 3V1h6.001z"/></svg></a></span></span></li><li><span class="avatar " style="background:var(--wmf-purple)" aria-hidden="true">G</span><span class="maint-list__name"><span class="author-ref"><span dir="auto">Grace Hopper</span><a class="author-ref__external" href="https://meta.wikimedia.org/wiki/User:Grace" target="_blank" rel="noopener nofollow" aria-label="External profile for Grace Hopper"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M8 7H3v10h10v-5h2v7H1V5h7z"/><path d="M19.001 2 19 8h-2V4.415l-9 9L6.586 12l9-8.999L12 3V1h6.001z"/></svg></a></span></span></li></ul>
				</div>
				<div class="panel">
					<h2 class="panel__title">Listing completeness</h2>
					<span class="signal" title="Listing 8 of 9 fields complete"><span class="meter" aria-hidden="true"><span class="meter__fill" style="width:89%"></span></span>8/9</span>
					<ul class="complete-list"><li><span class="complete-list__icon"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M18.154 3.837 8.034 16.62l-1.384.18-4.8-3.6 1.2-1.6 4.02 3.015 9.517-12.02z"/></svg></span><span>Description</span></li><li><span class="complete-list__icon"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M18.154 3.837 8.034 16.62l-1.384.18-4.8-3.6 1.2-1.6 4.02 3.015 9.517-12.02z"/></svg></span><span>Tool URL</span></li><li><span class="complete-list__icon"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M18.154 3.837 8.034 16.62l-1.384.18-4.8-3.6 1.2-1.6 4.02 3.015 9.517-12.02z"/></svg></span><span>Source repository</span></li><li><span class="complete-list__icon"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M18.154 3.837 8.034 16.62l-1.384.18-4.8-3.6 1.2-1.6 4.02 3.015 9.517-12.02z"/></svg></span><span>License</span></li><li><span class="complete-list__icon"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M18.154 3.837 8.034 16.62l-1.384.18-4.8-3.6 1.2-1.6 4.02 3.015 9.517-12.02z"/></svg></span><span>Keywords</span></li><li><span class="complete-list__icon"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M18.154 3.837 8.034 16.62l-1.384.18-4.8-3.6 1.2-1.6 4.02 3.015 9.517-12.02z"/></svg></span><span>Audience or task tagged</span></li><li><span class="complete-list__icon"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M18.154 3.837 8.034 16.62l-1.384.18-4.8-3.6 1.2-1.6 4.02 3.015 9.517-12.02z"/></svg></span><span>Documentation</span></li><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>Icon</span></li><li><span class="complete-list__icon"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M18.154 3.837 8.034 16.62l-1.384.18-4.8-3.6 1.2-1.6 4.02 3.015 9.517-12.02z"/></svg></span><span>Issue tracker or feedback</span></li></ul>
				</div>
				<!-- EXPERIMENTAL — usage stat. Needs: usage analytics the API doesn't expose. -->
				<div class="panel experimental">
					<h2 class="panel__title">Usage <span class="exp-badge">Experimental</span></h2>
					<p class="usage"><strong>6,315</strong> editors used this in the last 30 days</p>
				</div>
			</aside>
		</div>
	</div>`,
	history: `
		<div class="container page">
			<a class="back" href="/tools/hist">← Back to Hist Tool</a>
			<h1 class="page__title">Revision history</h1>
			<ul class="feed">
		<li><svg class="icon feed__ic" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M10 1a9 9 0 011 17.945V16.93A7.001 7.001 0 0010 3a7 7 0 00-4 12.743V13h2.001L8 18l-1 1H2v-2l2.346-.001A8.97 8.97 0 011 10a9 9 0 019-9"/><path d="M11 10h3.5v2H9V6h2z"/></svg>
			<span class="feed__main">Revision by <strong dir="auto">Demo User</strong> · <t|2026-02-02T00:00:00Z||> — <span dir="auto">demo edit</span> <span class="tag">current</span></span>
			<span class="feed__when">#d1</span></li>
		<li><svg class="icon feed__ic" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M10 1a9 9 0 011 17.945V16.93A7.001 7.001 0 0010 3a7 7 0 00-4 12.743V13h2.001L8 18l-1 1H2v-2l2.346-.001A8.97 8.97 0 011 10a9 9 0 019-9"/><path d="M11 10h3.5v2H9V6h2z"/></svg>
			<span class="feed__main">Revision by <strong dir="auto">Live User</strong> · <t|2026-01-01T00:00:00Z||></span>
			<span class="feed__when">#99</span></li></ul>
		</div>`,
	minimal: `
	<div class="container page">
		<a class="back" href="/search">← Back to tools</a>
		<header class="toolpage__head">
			<span class="avatar avatar--lg" style="background:var(--color-text-muted)" aria-hidden="true">M</span>
			<div class="toolpage__id">
				<h1 class="toolpage__title" dir="auto">Minimal Tool</h1>
				
				<div class="toolpage__by">by <span class="author-ref"><span dir="auto">Unknown</span></span></div>
				
				
				
				<div class="toolpage__glance"><span class="glance" dir="auto">Any wiki</span></div>
				<div class="toolpage__row">
					
					
					
					<span class="signal toolpage__freshness"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M10 1a9 9 0 011 17.945V16.93A7.001 7.001 0 0010 3a7 7 0 00-4 12.743V13h2.001L8 18l-1 1H2v-2l2.346-.001A8.97 8.97 0 011 10a9 9 0 019-9"/><path d="M11 10h3.5v2H9V6h2z"/></svg>
		<time class="toolpage__when" datetime="2026-01-01T00:00:00.000Z" title="Toolhub catalog listing last modified: 2026-01-01T00:00:00.000Z" aria-label="Toolhub catalog listing last modified: 2026-01-01T00:00:00.000Z">Toolhub listing updated recently</time>
	</span>
					<span class="signal">Maintained</span>
					<!-- EXPERIMENTAL — operational health. Needs: an uptime/health-check service. -->
					<span class="status status--green experimental"><span class="dot dot--green"></span>Healthy</span>
					<!-- EXPERIMENTAL — popularity. Needs: usage/view tracking the API doesn't expose. -->
					<span class="views experimental"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M3 17h16v2H1V1h2z"/><path d="M19 5v10H5v-1l4.5-5.5 3 3.5L18 5z"/></svg> 100 views</span>
				</div>
			</div>
			<div class="toolpage__cta">
				
				
				<!-- EXPERIMENTAL — Save to a list. Needs: POST/PUT /api/lists/ (Lane B). -->
				
			</div>
		</header>

		<div class="toolpage__grid">
			<div class="toolpage__main">
				<!-- EXPERIMENTAL — screenshots/preview. Needs: a screenshot field in the
				     toolinfo schema + image storage (no per-tool data possible here). -->
				<div class="experimental shotstrip">
					<div class="shotstrip__copy">
						<span class="exp-badge shotstrip__badge">Screenshots · Evolved preview</span>
						<span class="shotstrip__note">Toolhub has no screenshot field yet; these frames are placeholders.</span>
					</div>
					<div class="shotstrip__frames" aria-hidden="true">
						<div class="shot shot--hero"><span class="avatar avatar--lg" style="background:var(--color-text-muted)" aria-hidden="true">M</span></div>
						<div class="shot shot--split"><span></span><span></span></div>
						<div class="shot shot--stack"><span></span><span></span><span></span></div>
					</div>
				</div>

				<div class="prose"><em>No description provided.</em></div>
				<div class="tcard__tags toolpage__tags">—</div>

				<h2 class="toolpage__h2">Details</h2>
				<div class="detail__meta">
					<div><div class="meta__k">Type</div><div class="meta__v" dir="auto">—</div></div>
					<div><div class="meta__k">License</div><div class="meta__v" dir="auto">—</div></div>
					<div><div class="meta__k">Works on</div><div class="meta__v" dir="auto">Any wiki</div></div>
					<div><div class="meta__k">Interface languages</div><div class="meta__v" dir="auto">English (default)</div></div>
					<div><div class="meta__k">Technology</div><div class="meta__v" dir="auto">—</div></div>
					<div><div class="meta__k">Audiences</div><div class="meta__v" dir="auto">—</div></div>
				</div>

				<!-- EXPERIMENTAL — thanks. Needs: an authenticated appreciation event model with abuse controls. -->
				<div class="experimental thanks">
					<h2 class="toolpage__h2">Thanks <span class="exp-badge">Experimental</span></h2>
					<div class="thanks__agg">
						<span class="thanks__icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M11.039 3.656c2.158-2.332 5.937-2.179 7.893.318a4.99 4.99 0 01-.272 6.487L10.757 19H9.243L1.34 10.461a4.99 4.99 0 01-.272-6.487c1.956-2.497 5.735-2.65 7.893-.318L10 4.776z"/></svg></span>
						<span class="thanks__score">8</span>
						<span class="thanks__count">people thanked</span>
					</div>
					<button class="btn btn--outline btn--md" type="button" disabled>Thank maintainers</button>
				</div>

				
				
			</div>

			<aside class="toolpage__side">
				<div class="panel">
					<h2 class="panel__title">Get started</h2>
					<div class="toolpage__actions"><span class="meta__v">No links provided</span></div>
					<div class="toolpage__sub">
						<a href="/tools/minimal/history">View history</a>
						<a href="/tools/minimal/edit">Suggest an edit</a>
					</div>
				</div>
				<div class="panel">
					<h2 class="panel__title">Maintainers</h2>
					<ul class="maint-list"><li><span class="avatar " style="background:var(--wmf-purple)" aria-hidden="true">U</span><span class="maint-list__name"><span class="author-ref"><span dir="auto">Unknown</span></span></span></li></ul>
				</div>
				<div class="panel">
					<h2 class="panel__title">Listing completeness</h2>
					<span class="signal" title="Listing 0 of 9 fields complete"><span class="meter" aria-hidden="true"><span class="meter__fill" style="width:0%"></span></span>0/9</span>
					<ul class="complete-list"><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>Description</span></li><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>Tool URL</span></li><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>Source repository</span></li><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>License</span></li><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>Keywords</span></li><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>Audience or task tagged</span></li><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>Documentation</span></li><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>Icon</span></li><li><span class="complete-list__icon complete-list__icon--empty">○</span><span>Issue tracker or feedback</span></li></ul>
				</div>
				<!-- EXPERIMENTAL — usage stat. Needs: usage analytics the API doesn't expose. -->
				<div class="panel experimental">
					<h2 class="panel__title">Usage <span class="exp-badge">Experimental</span></h2>
					<p class="usage"><strong>2,943</strong> editors used this in the last 30 days</p>
				</div>
			</aside>
		</div>
	</div>`,
	notfound: `
		<div class="container page">
			<a class="back" href="/search">← Back to tools</a>
			<h1 class="page__title">Tool not found</h1>
			<p class="page__intro">The record for <code dir="auto">ghost</code> may have been <strong>deleted, renamed, or never registered</strong>.</p>
			<p><a href="/search?q=ghost">Search for "ghost"</a> · <a href="/search">Browse all tools</a></p>
		</div>`
};

function expect(name, actual) {
	if (BAKE) {
		fs.writeFileSync(`${SCRATCH}/tool__${name}.txt`, actual);
		return;
	}
	assert.equal(actual, S[name], name);
}

function toolFixture(name, o = {}) {
	return {
		name,
		title: o.title ?? name,
		description: o.description ?? "",
		url: o.url ?? "",
		icon: o.icon ?? null,
		keywords: o.keywords ?? [],
		maintainer: o.maintainer ?? "Unknown",
		authors: o.authors ?? [],
		authorObjs: o.authorObjs ?? [],
		wikidata: o.wikidata ?? null,
		subtitle: o.subtitle ?? null,
		sponsor: o.sponsor ?? [],
		replacedBy: o.replacedBy ?? null,
		toolType: o.toolType ?? null,
		license: o.license ?? null,
		repository: o.repository ?? null,
		apiUrl: o.apiUrl ?? null,
		technologyUsed: o.technologyUsed ?? [],
		audiences: o.audiences ?? [],
		tasks: o.tasks ?? [],
		forWikis: o.forWikis ?? [],
		uiLanguages: o.uiLanguages ?? [],
		urlAlternates: o.urlAlternates ?? [],
		botUsername: o.botUsername ?? null,
		openhubId: o.openhubId ?? null,
		privacyPolicy: o.privacyPolicy ?? null,
		contentTypes: o.contentTypes ?? [],
		subjectDomains: o.subjectDomains ?? [],
		userDocs: o.userDocs ?? null,
		userDocsUrls: o.userDocsUrls ?? [],
		devDocs: o.devDocs ?? null,
		devDocsUrls: o.devDocsUrls ?? [],
		feedback: o.feedback ?? null,
		feedbackUrls: o.feedbackUrls ?? [],
		privacyPolicyUrls: o.privacyPolicyUrls ?? [],
		bugtracker: o.bugtracker ?? null,
		bugtrackerUrls: o.bugtrackerUrls ?? [],
		translate: o.translate ?? null,
		translateUrls: o.translateUrls ?? [],
		toolinfoUrl: o.toolinfoUrl ?? null,
		catalogMetadata: o.catalogMetadata ?? {},
		skillMetadata: o.skillMetadata ?? null,
		evolvedMetadata: o.evolvedMetadata ?? null,
		deprecated: o.deprecated ?? false,
		experimental: o.experimental ?? false,
		modified: o.modified ?? "2026-01-01T00:00:00Z",
		origin: o.origin ?? "crawler",
		weeklyViews: o.weeklyViews ?? 100,
		...o
	};
}

beforeEach(() => {
	localStorage.clear();
	applyExp(false);
	setServerUser(null);
	window.history.replaceState({}, "", "/tools/test-tool");
	document.body.innerHTML = "";
	for (const fn of Object.values(h)) fn.mockReset();
	h.isNewTool.mockReturnValue(false);
	h.listMemberships.mockResolvedValue(new Map());
	h.attachEvolvedSummaries.mockImplementation(async (tools) => tools);
	h.nearestNeighbors.mockReturnValue([]);
	h.getSimilarityIndex.mockResolvedValue({ tools: [], byName: new Map(), vectors: new Map() });
	h.egoGraph.mockResolvedValue({ nodes: [], edges: [] });
	h.demoRevisionsFor.mockReturnValue([]);
	h.apiGet.mockResolvedValue({ results: [] });
	h.officialWrite.mockResolvedValue({ result: "official", syncStatus: "official" });
	h.officialWriteAvailable.mockReturnValue(false);
	h.backendGetJson.mockImplementation((path) =>
		Promise.resolve(path.includes("/media/") ? { results: [] } : { thanks: {}, usage30d: {}, health: {} })
	);
	h.serverWrite.mockResolvedValue({ ok: true });
});

/** @param {string} audience */
function respondWithViewerAudience(audience) {
	h.backendGetJson.mockImplementation((path) =>
		Promise.resolve(
			path.includes("/viewer-context/")
				? { audience }
				: path.includes("/media/")
					? { results: [] }
					: { thanks: {}, usage30d: {}, health: {} }
		)
	);
}

/* ---------------- viewTool ---------------- */

test("viewTool not found", async () => {
	h.getTool.mockResolvedValue(null);
	const r = await tool.viewTool("ghost");
	assert.equal(r.title, "Tool not found — Toolhub");
	expect("notfound", r.html);
});

test("viewTool minimal (signed out, sparse fields, no related, no ego)", async () => {
	h.getTool.mockResolvedValue(toolFixture("minimal", { title: "Minimal Tool" }));
	const r = await tool.viewTool("minimal");
	assert.equal(r.title, "Minimal Tool — Toolhub");
	assert.ok(r.html.includes('<h1 class="toolpage__title" dir="auto">Minimal Tool</h1>'));
	assert.ok(r.html.includes('<h2 class="panel__title">Actions</h2>'));
	assert.ok(r.html.includes('href="/tools/minimal/history"'));
	assert.ok(r.html.includes('href="/tools/minimal/edit"'));
	assert.ok(r.html.includes("Suggest an edit"));
	assert.ok(!r.html.includes("Save to favorites"));
	assert.ok(!r.html.includes("shotstrip"));
	assert.ok(!r.html.includes("thanks__agg"));
	assert.ok(!r.html.includes("views experimental"));
	assert.ok(!r.html.includes("Usage <span"));
});

test("viewTool links approved skill relationships to their catalog details", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("minimal", {
			relatedArtifacts: [{ name: "Find <tools>", evolved: { artifact_id: "skill:example/find-tools" } }]
		})
	);
	const result = await tool.viewTool("minimal");
	document.body.innerHTML = result.html;
	const link = document.querySelector('[aria-labelledby="related-skills-title"] a');
	assert.equal(link.textContent, "Find <tools>");
	assert.equal(link.getAttribute("href"), "/search?artifact_type=skill&artifact_id=skill%3Aexample%2Ffind-tools");
});

test("viewTool labels repository risk and treats finding paths as text", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("example", {
			securityRisk: {
				status: "signals_found",
				revision: "abcdef1234567890",
				coverage: { sourceFilesSampled: 3 },
				findings: [{ rule: "prompt_instruction_override", path: "<em>/AGENTS.md", line: 12 }]
			}
		})
	);
	const result = await tool.viewTool("example");
	document.body.innerHTML = result.html;
	const summary = [...document.querySelectorAll("summary")].find((item) =>
		item.textContent.includes("Potential security risks found")
	);
	assert.ok(summary);
	const details = summary.parentElement;
	assert.ok(details.textContent.includes("3 files at revision abcdef123456"));
	assert.equal(details.querySelector("code").textContent, "<em>/AGENTS.md:12");
	assert.equal(details.querySelector("em"), null);
});

test("viewTool renders per-field lang attributes from Toolhub language metadata", async () => {
	h.nearestNeighbors.mockReturnValue([
		{ tool: toolFixture("rel-fr", { title: "Voisin", titleLanguage: "fr" }), shared: [] }
	]);
	h.getSimilarityIndex.mockResolvedValue({
		tools: [toolFixture("rel-fr", { title: "Voisin", titleLanguage: "fr" })]
	});
	h.getTool.mockResolvedValue(
		toolFixture("outil", {
			title: "Outil",
			titleLanguage: "fr",
			subtitle: "Sous-titre",
			subtitleLanguage: "fr",
			description: "Une description en français.",
			descriptionLanguage: "fr"
		})
	);
	const r = await tool.viewTool("outil");
	assert.ok(r.html.includes('<h1 class="toolpage__title" dir="auto" lang="fr">Outil</h1>'));
	assert.ok(r.html.includes('<p class="toolpage__subtitle" dir="auto" lang="fr">Sous-titre</p>'));
	assert.ok(r.html.includes('<div class="prose" dir="auto" lang="fr"><p>Une description en français.</p></div>'));
	const mountedHtml = await mountedDetailHtml(r, "outil");
	assert.ok(mountedHtml.includes('class="related__title"'));
	assert.ok(mountedHtml.includes('dir="auto" lang="fr">Voisin</button>'));
});

test("viewTool full (signed in, rich fields, related + ego graph)", async () => {
	applyExp(true);
	setServerUser("Grace Hopper");
	h.listMemberships.mockResolvedValue(new Map([["full", [{ id: "L1", title: "List One" }]]]));
	h.nearestNeighbors.mockReturnValue([
		{ tool: toolFixture("rel-1", { title: "Related One", maintainer: "Maint R" }), shared: ["maps", "commons"] },
		{ tool: toolFixture("rel-2", { title: "Related Two", deprecated: true }), shared: [] }
	]);
	h.egoGraph.mockResolvedValue({
		nodes: [{ id: "full" }, { id: "rel-1" }, { id: "rel-2" }],
		edges: [{ source: "full", target: "rel-1", weight: 0.5 }]
	});
	const t = toolFixture("full", {
		title: "Full Tool",
		subtitle: "A subtitle",
		description: "A **bold** description with enough length to render markdown here.",
		url: "https://example.org/full",
		repository: "https://github.com/example/full",
		apiUrl: "https://example.org/full/api",
		userDocs: "https://example.org/full/docs",
		devDocs: "https://example.org/full/dev",
		feedback: "https://example.org/full/feedback",
		bugtracker: "https://github.com/example/full/issues",
		translate: "https://translatewiki.net/full",
		license: "GPL-3.0-or-later",
		toolType: "web app",
		wikidata: "Q123",
		sponsor: ["Wikimedia Foundation"],
		keywords: ["maps", "commons"],
		audiences: ["editors"],
		tasks: ["editing"],
		forWikis: ["commons.wikimedia.org"],
		uiLanguages: ["en", "fr"],
		technologyUsed: ["JavaScript", "Python"],
		contentTypes: ["data::structured"],
		subjectDomains: ["maps"],
		authors: ["Ada Lovelace", "Grace Hopper"],
		authorObjs: [
			{ name: "Ada Lovelace", url: "https://example.org/ada", wikiUsername: "Ada" },
			{ name: "Grace Hopper", url: null, wikiUsername: "Grace" }
		]
	});
	h.getTool.mockResolvedValue(t);
	const r = await tool.viewTool("full");
	assert.equal(r.title, "Full Tool — Toolhub");
	assert.ok(r.html.includes('<h1 class="toolpage__title" dir="auto">Full Tool</h1>'));
	assert.ok(r.html.includes('data-fav="full"'));
	assert.ok(r.html.includes('href="/tools/full/edit"'));
	assert.ok(r.html.includes('href="/tools/full/edit-annotations"'));
	assert.ok(r.html.includes('class="toolpage__management"'));
	assert.equal((r.html.match(/Open tool<\/a>/g) || []).length, 1);
	assert.ok(r.html.includes("Contribute"));
	assert.ok(!r.html.includes("Maintainer actions"));
	assert.ok(r.html.includes("Suggest tool changes"));
	assert.ok(r.html.includes("Contribute annotations"));
	assert.ok(!r.html.includes("shotstrip"));
	assert.ok(!r.html.includes("thanks__agg"));
	assert.ok(!r.html.includes("views experimental"));
	assert.ok(!r.html.includes("Usage <span"));
	const mountedHtml = await mountedDetailHtml(r, "full");
	assert.ok(mountedHtml.includes("Related tools"));
	assert.ok(mountedHtml.includes("Neighborhood"));
});

test("viewTool displays complete metadata including skill target projects", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("skill", {
			title: "A skill",
			toolType: "skill",
			forWikis: ["en.wikipedia.org"],
			tasks: ["analysis"],
			contentTypes: ["data::structured"],
			subjectDomains: ["science"],
			botUsername: "SkillBot",
			openhubId: "openhub-42",
			privacyPolicy: "https://example.org/privacy",
			urlAlternates: [{ language: "fr", url: "https://fr.example/skill" }],
			userDocsUrls: [{ language: "fr", url: "https://fr.example/docs" }],
			catalogMetadata: {
				name: "skill",
				url_alternates: [{ language: "fr", url: "https://fr.example/skill" }],
				skill: { name: "lookup", projects: ["enwiki", "wikidatawiki"], resources: ["r1"] },
				custom_field: { nested: true }
			},
			skillMetadata: [
				{
					name: "lookup",
					projects: ["enwiki", "wikidatawiki"],
					root: "skills/lookup",
					entrypoint: "SKILL.md",
					resources: ["resource://lookup"]
				},
				{
					name: "summarize",
					projects: ["commonswiki"],
					root: "skills/summarize",
					entrypoint: "SKILL.md"
				}
			],
			catalogProjection: {
				provenance: {
					tasks: [{ value: "analysis", source: "official_toolhub", effective: true }],
					content_types: [{ value: "data::structured", source: "official_toolhub", effective: true }],
					subject_domains: [{ value: "science", source: "official_toolhub", effective: true }],
					privacy_policy_url: [
						{
							value: { language: "en", url: "https://example.org/privacy" },
							source: "official_toolhub",
							effective: true
						}
					]
				}
			}
		})
	);
	const r = await tool.viewTool("skill");
	assert.ok(r.html.includes("Projects / wikis"));
	assert.ok(r.html.includes("enwiki"));
	assert.ok(r.html.includes("wikidatawiki"));
	assert.ok(r.html.includes("summarize"));
	assert.ok(r.html.includes("commonswiki"));
	assert.ok(r.html.includes("Content types"));
	assert.ok(r.html.includes("Subject domains"));
	assert.ok(r.html.includes("Privacy policy"));
	assert.ok(r.html.includes("Complete catalog metadata"));
	assert.ok(r.html.includes("custom_field"));
	assert.ok(r.html.includes('href="https://example.org/privacy"'));
	assert.ok(hasExactMetadataUrl(r.html, "https://fr.example/skill"));
});

test("viewTool renders every catalog provenance field and safe metadata variant", async () => {
	const fields = [
		"api_url",
		"audiences",
		"available_ui_languages",
		"bot_username",
		"bugtracker_url",
		"content_types",
		"description",
		"developer_docs_url",
		"feedback_url",
		"for_wikis",
		"icon",
		"keywords",
		"license",
		"openhub_id",
		"privacy_policy_url",
		"replaced_by",
		"repository",
		"sponsor",
		"subject_domains",
		"subtitle",
		"tasks",
		"technology_used",
		"title",
		"tool",
		"tool_type",
		"toolinfo_url",
		"translate_url",
		"url",
		"url_alternates",
		"user_docs_url",
		"wikidata_qid"
	];
	const provenance = Object.fromEntries(
		fields.map((field) => [
			field,
			[
				{
					value: field === "url_alternates" ? { language: "fr", url: "https://fr.example/all" } : "x",
					source: "official_toolhub",
					sourceUrl: "https://example.org/source",
					effective: true
				}
			]
		])
	);
	provenance.api_url = [
		provenance.api_url[0],
		{ value: "https://example.org/stale", source: "repository_analysis", effective: false, valid: false }
	];
	provenance.empty_field = [];
	provenance.future_field = [{ value: "future", source: "", effective: true }];
	const cyclic = {};
	cyclic.self = cyclic;
	h.getTool.mockResolvedValue(
		toolFixture("all-metadata", {
			title: "All metadata",
			toolType: "skill",
			url: "https://example.org/all",
			repository: "https://github.com/example/all",
			apiUrl: "https://example.org/all/api",
			userDocs: "https://example.org/all/docs",
			devDocs: "https://example.org/all/dev",
			feedback: "https://example.org/all/feedback",
			bugtracker: "https://example.org/all/issues",
			privacyPolicy: "https://example.org/all/privacy",
			translate: "https://translatewiki.net/all",
			forWikis: ["fallbackwiki"],
			catalogMetadata: { empty: "", missing: null, emptyList: [], cyclic },
			skillMetadata: {
				skills: [
					{
						title: "Nested skill",
						targetProjects: ["enwiki"],
						path: "skills/nested",
						entry_point: "SKILL.md",
						visibility: "public",
						reviewStatus: "approved",
						resourceUris: ["resource://nested"]
					},
					{ name: "Fallback projects" }
				]
			},
			catalogProjection: { provenance, validation: { repository: { reachable: false } } }
		})
	);
	const r = await tool.viewTool("all-metadata");
	for (const label of [
		"API URL",
		"Audiences",
		"Interface languages",
		"Bot username",
		"Bug tracker",
		"Content types",
		"Description",
		"Developer documentation",
		"Feedback",
		"Wikimedia projects",
		"Icon",
		"Keywords",
		"License",
		"OpenHub ID",
		"Privacy policy",
		"Replaced by",
		"Repository",
		"Sponsor",
		"Subject domains",
		"Subtitle",
		"Tasks",
		"Technologies",
		"Title",
		"Tool",
		"Tool type",
		"Toolinfo URL",
		"Translation",
		"Tool URL",
		"Alternate URLs",
		"User documentation",
		"Wikidata ID",
		"Future field"
	]) {
		assert.ok(r.html.includes(label), `missing provenance label: ${label}`);
	}
	assert.ok(r.html.includes("URL currently unreachable"));
	assert.ok(r.html.includes("invalid evidence retained"));
	assert.ok(r.html.includes("Unknown source"));
	assert.ok(r.html.includes("Nested skill"));
	assert.ok(r.html.includes("fallbackwiki"));
});

test("viewTool labels invalid source and issue metadata instead of linking it", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("badlinks", {
			title: "Bad Links",
			url: "https://example.org/tool",
			repository: "https://exa mple.org/repo",
			bugtracker: "javascript:alert(1)"
		})
	);
	const r = await tool.viewTool("badlinks");
	assert.ok(r.html.includes('href="https://example.org/tool"'));
	assert.ok(!r.html.includes('href="https://exa mple.org/repo"'));
	assert.ok(!r.html.includes('href="javascript:alert(1)"'));
	assert.ok(
		r.html.includes(
			'<span class="linkout-bad" role="note" aria-label="Source code: invalid URL" data-url-state="invalid">'
		)
	);
	assert.ok(
		r.html.includes(
			'<span class="linkout-bad" role="note" aria-label="Report a bug: invalid URL" data-url-state="invalid">'
		)
	);
});

test("viewTool deprecated with replacement (string name) + field provenance labels", async () => {
	applyExp(true);
	setServerUser("Grace Hopper");
	h.isNewTool.mockReturnValue(true);
	const t = toolFixture("dep", {
		title: "Deprecated Tool",
		deprecated: true,
		replacedBy: "replacement-tool",
		edited: true,
		annotated: true
	});
	h.getTool.mockResolvedValue(t);
	const r = await tool.viewTool("dep");
	assert.ok(r.html.includes('Replaced by <a href="/tools/replacement-tool"'));
	assert.ok(r.html.includes("Saved locally"));
	assert.ok(r.html.includes("Core fields"));
	assert.ok(r.html.includes("Community annotations"));
	assert.ok(!r.html.includes("Demo submission"));
	assert.ok(!r.html.includes("Edited · demo"));
	assert.ok(!r.html.includes("Community annotations · demo"));
	assert.ok(!r.html.includes("shotstrip"));
	assert.ok(!r.html.includes("thanks__agg"));
	assert.ok(!r.html.includes("views experimental"));
	assert.ok(!r.html.includes("Usage <span"));
});

test("viewTool renders real Evolved signals, approved media, thanks, and media submit", async () => {
	applyExp(true);
	setServerUser("Grace Hopper");
	h.getTool.mockResolvedValue(toolFixture("sig", { title: "Signal Tool", url: "https://sig.example" }));
	h.backendGetJson.mockImplementation((path) =>
		Promise.resolve(
			path.includes("/media/")
				? {
						results: [
							{ url: "javascript:alert(1)", title: "Rejected screenshot", license: "CC0" },
							{ url: "https://img.example/untitled.png" },
							{
								url: "https://img.example/sig.png",
								title: "Signal screenshot",
								license: "CC-BY-SA-4.0"
							}
						]
					}
				: { thanks: { count: 2, userThanked: false }, usage30d: { count: 5 }, health: { status: "healthy" } }
		)
	);
	const r = await tool.viewTool("sig");
	assert.ok(r.html.includes("data-evolved-signals-slot"));
	assert.ok(r.html.includes("data-media-slot"));
	document.body.innerHTML = r.html;
	r.mount();
	await tick();
	await tick();
	assert.ok(document.body.innerHTML.includes("2 thanks on Evolved"));
	assert.ok(document.body.innerHTML.includes("5 Evolved interactions in 30 days"));
	assert.ok(document.body.innerHTML.includes("Evolved health: healthy"));
	assert.ok(document.body.innerHTML.includes("Screenshots · Evolved data"));
	assert.ok(document.body.innerHTML.includes("Screenshot · Evolved data</figcaption>"));
	assert.ok(document.body.innerHTML.includes("Signal screenshot"));
	assert.ok(document.body.innerHTML.includes("Signal screenshot · CC-BY-SA-4.0 · Evolved data"));
	assert.deepEqual(h.serverWrite.mock.calls[0], ["POST", "/v1/tools/sig/events/", { eventType: "view" }]);
	document.querySelector("[data-thanks]").click();
	await tick();
	assert.deepEqual(h.serverWrite.mock.calls[1], ["POST", "/v1/tools/sig/thanks/"]);
	document.querySelector("[data-media-url]").value = "https://img.example/next.png";
	document.querySelector("[data-media-license]").value = "CC0-1.0";
	document.querySelector("[data-media-source]").value = "Maintainer";
	document.querySelector("[data-media-form]").dispatchEvent(new Event("submit", { cancelable: true }));
	await tick();
	assert.deepEqual(h.serverWrite.mock.calls[2], [
		"POST",
		"/v1/tools/sig/media/",
		{ url: "https://img.example/next.png", license: "CC0-1.0", source: "Maintainer" }
	]);
	assert.ok(document.querySelector("[data-media-result]").textContent.includes("submitted for review"));
});

test("viewTool includes eager local health and maintainer summaries", async () => {
	h.getTool.mockResolvedValue(toolFixture("score-tool", { title: "Score Tool" }));
	h.attachEvolvedSummaries.mockImplementation(async (tools) => {
		tools[0].evolvedSummary = {
			health: {
				score: 100,
				grade: "strong",
				sourceHealth: {
					repository: {
						branch: "main",
						commitSha: "0123456789abcdef",
						lastCommitAt: "2026-07-29T12:00:00Z"
					}
				},
				dimensions: [
					{
						key: "maintainer-status",
						label: "Maintainer status",
						score: 100,
						weight: 1.25,
						confidence: 0.85,
						status: "maintained",
						summary: "Derived from deterministic maintainer signals.",
						includedInScore: true
					}
				],
				calculation: { dimensionCount: 1, includedDimensionCount: 1, includedWeight: 1.25 }
			},
			maintainer: {
				counts: { maintainers: 3, verifiedMaintainers: 1, activeMaintainers: 1 }
			},
			maintainerDimension: { status: "maintained", bestConfidence: 95 }
		};
		return tools;
	});
	const r = await tool.viewTool("score-tool");

	assert.ok(r.html.includes("Health 100"));
	assert.ok(r.html.includes("Maintained"));
	assert.ok(r.html.includes("Toolhub listing updated recently"));
	assert.ok(r.html.includes("Repository updated recently"));
	assert.ok(r.html.includes("Last known repository commit: 0123456789abcdef"));
	assert.ok(r.html.includes("Calculation: weighted average across 1 of 1 dimensions"));
	assert.ok(r.html.includes("100 × 1.25 = 125 weighted points."));
	assert.ok(r.html.includes("125 weighted points ÷ 1.25 total weight = 100; rounded to 100."));
});

test("viewTool does not block first render on slow secondary discovery", async () => {
	h.getTool.mockResolvedValue(toolFixture("fast-core", { title: "Fast Core" }));
	h.listMemberships.mockReturnValue(new Promise(() => {}));
	h.getSimilarityIndex.mockReturnValue(new Promise(() => {}));
	h.egoGraph.mockReturnValue(new Promise(() => {}));

	const started = Date.now();
	const r = await tool.viewTool("fast-core");

	assert.ok(Date.now() - started < 1200);
	assert.ok(r.html.includes("Fast Core"));
	assert.ok(!r.html.includes("related-title"));
	assert.ok(!r.html.includes("neighborhood-title"));
});

test("viewTool keeps rendering when Evolved signal and media reads fail", async () => {
	h.getTool.mockResolvedValue(toolFixture("overlay-down", { title: "Overlay Down" }));
	h.backendGetJson.mockRejectedValue(new Error("overlay down"));
	const r = await tool.viewTool("overlay-down");
	assert.ok(r.html.includes("Overlay Down"));
	assert.ok(!r.html.includes("thanks__agg"));
	assert.ok(!r.html.includes("tool-media__grid"));
});

test("viewTool renders all local sync errors", async () => {
	setServerUser("Writer");
	h.getTool.mockResolvedValue(
		toolFixture("sync-errors", {
			title: "Sync Errors",
			lastError: "create failed",
			editLastError: "edit failed",
			annotationLastError: "annotation failed",
			viewerOwned: true,
			editViewerOwned: true,
			annotationViewerOwned: true
		})
	);
	const r = await tool.viewTool("sync-errors");
	assert.ok(r.html.includes("Toolhub response: create failed"));
	assert.ok(r.html.includes("Toolhub response: edit failed"));
	assert.ok(r.html.includes("Toolhub response: annotation failed"));
});

test("viewTool keeps foreign sync diagnostics private and shows a reconciliation notice", async () => {
	setServerUser("Reader");
	h.getTool.mockResolvedValue(
		toolFixture("foreign-sync", {
			title: "Foreign Sync",
			edited: true,
			editSyncStatus: "local_fallback",
			editLastError: "private permission response",
			editViewerOwned: false
		})
	);
	const r = await tool.viewTool("foreign-sync");
	assert.ok(r.html.includes("Some tool data needs to be reconciled with official Toolhub."));
	assert.ok(!r.html.includes("private permission response"));
	assert.ok(!r.html.includes("Toolhub response:"));
});

test("viewTool thanks button removes an existing thank", async () => {
	applyExp(true);
	setServerUser("Grace Hopper");
	h.getTool.mockResolvedValue(toolFixture("thanked", { title: "Thanked Tool" }));
	h.backendGetJson.mockImplementation((path) =>
		Promise.resolve(path.includes("/media/") ? { results: [] } : { thanks: { count: 1, userThanked: true } })
	);
	const r = await tool.viewTool("thanked");
	document.body.innerHTML = r.html;
	r.mount();
	await tick();
	await tick();
	document.querySelector("[data-thanks]").click();
	await tick();
	assert.deepEqual(h.serverWrite.mock.calls[1], ["DELETE", "/v1/tools/thanked/thanks/"]);
	assert.equal(document.querySelector("[data-thanks]").getAttribute("data-thanked"), "0");
	assert.equal(document.querySelector("[data-signals-result]").textContent, "Thanks removed.");
});

test("viewTool reports thanks and media write failures", async () => {
	applyExp(true);
	setServerUser("Grace Hopper");
	h.getTool.mockResolvedValue(toolFixture("writefail", { title: "Write Fail" }));
	h.serverWrite.mockResolvedValueOnce({ ok: true }).mockRejectedValue(new Error("nope"));
	const r = await tool.viewTool("writefail");
	document.body.innerHTML = r.html;
	r.mount();
	await tick();
	await tick();
	document.querySelector("[data-thanks]").click();
	await tick();
	assert.equal(document.querySelector("[data-signals-result]").className, "at__result at__result--err");
	assert.equal(document.querySelector("[data-signals-result]").textContent, "Could not update thanks.");
	document.querySelector("[data-media-form]").dispatchEvent(new Event("submit", { cancelable: true }));
	await tick();
	assert.equal(document.querySelector("[data-media-result]").className, "at__result at__result--err");
	assert.equal(document.querySelector("[data-media-result]").textContent, "Could not submit screenshot.");
});

test("viewTool signed-in detail delete publishes official Toolhub delete", async () => {
	setServerUser("Grace Hopper");
	h.officialWriteAvailable.mockReturnValue(true);
	respondWithViewerAudience("tool_manager");
	h.getTool.mockResolvedValue(toolFixture("delete-me", { title: "Delete Me", origin: "api" }));
	const r = await tool.viewTool("delete-me");
	assert.ok(r.html.includes("data-tool-delete"), "delete action is rendered on the detail page");
	document.body.innerHTML = r.html;
	r.mount();
	document.querySelector("[data-tool-delete]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await tick();
	assert.deepEqual(h.officialWrite.mock.calls[0], ["DELETE", "/v1/write/tools/delete-me/"]);
	assert.deepEqual(h.clearLocalToolDraft.mock.calls[0], ["delete-me"]);
	assert.equal(h.clearApiCache.mock.calls.length, 1);
	assert.deepEqual(h.navigateTo.mock.calls.at(-1), ["/my-tools"]);
});

test("viewTool signed-in detail delete reports official failure and stays put", async () => {
	setServerUser("Grace Hopper");
	h.officialWriteAvailable.mockReturnValue(true);
	respondWithViewerAudience("tool_manager");
	h.officialWrite.mockRejectedValue(new Error("permission denied"));
	h.getTool.mockResolvedValue(toolFixture("delete-fail", { title: "Delete Fail", origin: "api" }));
	const r = await tool.viewTool("delete-fail");
	document.body.innerHTML = r.html;
	r.mount();
	document.querySelector("[data-tool-delete]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await tick();
	assert.deepEqual(h.officialWrite.mock.calls[0], ["DELETE", "/v1/write/tools/delete-fail/"]);
	assert.equal(h.clearLocalToolDraft.mock.calls.length, 0);
	assert.equal(h.clearApiCache.mock.calls.length, 0);
	assert.equal(h.navigateTo.mock.calls.length, 0);
	assert.ok(document.querySelector("[data-tool-delete-result]").textContent.includes("permission denied"));
});

test("viewTool does not render official delete for local-only tool records", async () => {
	setServerUser("Grace Hopper");
	h.officialWriteAvailable.mockReturnValue(true);
	respondWithViewerAudience("tool_manager");
	h.isNewTool.mockReturnValue(true);
	h.getTool.mockResolvedValue(toolFixture("local-only", { title: "Local Only" }));
	const r = await tool.viewTool("local-only");
	assert.ok(!r.html.includes("data-tool-delete"), "local-only tools use the edit-form discard path");
});

test("viewTool reserves maintainer wording for a verified maintainer audience", async () => {
	setServerUser("Verified Maintainer");
	h.officialWriteAvailable.mockReturnValue(true);
	respondWithViewerAudience("verified_maintainer");
	h.getTool.mockResolvedValue(toolFixture("maintainer-actions", { title: "Maintainer Actions" }));

	const r = await tool.viewTool("maintainer-actions");

	assert.ok(r.html.includes('aria-label="Maintainer actions"'));
	assert.ok(r.html.includes("Manage relationships"));
	assert.ok(r.html.includes("Edit tool</a>"));
	assert.ok(r.html.includes("Edit annotations</a>"));
	assert.ok(!r.html.includes("data-tool-delete"), "maintainership does not imply Toolhub record deletion");
});

test("viewTool labels tool management separately and allows capability-gated deletion", async () => {
	setServerUser("Record Owner");
	h.officialWriteAvailable.mockReturnValue(true);
	respondWithViewerAudience("tool_manager");
	h.getTool.mockResolvedValue(toolFixture("record-actions", { title: "Record Actions", origin: "api" }));

	const r = await tool.viewTool("record-actions");

	assert.ok(r.html.includes('aria-label="Tool management"'));
	assert.ok(r.html.includes("Edit Toolhub record"));
	assert.ok(!r.html.includes("Maintainer actions"));
	assert.ok(r.html.includes("data-tool-delete"));
});

test("viewTool fails closed to contributor wording when viewer context is unavailable", async () => {
	setServerUser("Audit Account");
	h.officialWriteAvailable.mockReturnValue(true);
	h.backendGetJson.mockImplementation((path) =>
		path.includes("/viewer-context/")
			? Promise.reject(new Error("context unavailable"))
			: Promise.resolve(path.includes("/media/") ? { results: [] } : { thanks: {}, usage30d: {}, health: {} })
	);
	h.getTool.mockResolvedValue(toolFixture("audit-actions", { title: "Audit Actions", origin: "api" }));

	const r = await tool.viewTool("audit-actions");

	assert.ok(r.html.includes('aria-label="Contribute"'));
	assert.ok(!r.html.includes("Maintainer actions"));
	assert.ok(!r.html.includes("data-tool-delete"), "an OAuth token alone is not per-tool record authority");
});

test("viewTool deprecated with replacement as URL", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("dep2", { title: "Dep2", deprecated: true, replacedBy: "https://example.org/new" })
	);
	const r = await tool.viewTool("dep2");
	assert.ok(r.html.includes('Replaced by <a href="https://example.org/new"'), "url replacement linked externally");
});

test("viewTool deprecated with replacement as object (name)", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("dep3", { title: "Dep3", deprecated: true, replacedBy: { name: "obj-replacement" } })
	);
	const r = await tool.viewTool("dep3");
	assert.ok(r.html.includes('Replaced by <a href="/tools/obj-replacement"'), "object replacement linked internally");
});

test("viewTool deprecated but no replacement → no notice", async () => {
	h.getTool.mockResolvedValue(toolFixture("dep4", { title: "Dep4", deprecated: true, replacedBy: null }));
	const r = await tool.viewTool("dep4");
	assert.ok(!r.html.includes("toolpage__notice"), "no replacement notice");
});

test("viewTool sponsor as object with url, and as plain object without url", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("sp", {
			title: "Sp",
			sponsor: [{ name: "Sponsor A", url: "https://sponsor.example" }, { name: "Sponsor B" }]
		})
	);
	const r = await tool.viewTool("sp");
	assert.ok(r.html.includes('<a href="https://sponsor.example" target="_blank" rel="noopener nofollow"'));
	assert.ok(r.html.includes(">Sponsor B</span>"));
});

test("viewTool ego graph with fewer than 3 nodes → no neighborhood section", async () => {
	h.getTool.mockResolvedValue(toolFixture("eg", { title: "Eg" }));
	h.egoGraph.mockResolvedValue({ nodes: [{ id: "eg" }, { id: "x" }], edges: [] });
	const r = await tool.viewTool("eg");
	assert.ok(!r.html.includes("neighborhood-title"), "no neighborhood with <3 nodes");
});

test("viewTool ego graph throws → no neighborhood section", async () => {
	h.getTool.mockResolvedValue(toolFixture("eg2", { title: "Eg2" }));
	h.egoGraph.mockRejectedValue(new Error("graph down"));
	const r = await tool.viewTool("eg2");
	assert.ok(!r.html.includes("neighborhood-title"));
});

test("viewTool similarity index throws → no related section", async () => {
	h.getTool.mockResolvedValue(toolFixture("sim", { title: "Sim" }));
	h.getSimilarityIndex.mockRejectedValue(new Error("sim down"));
	const r = await tool.viewTool("sim");
	assert.ok(!r.html.includes("related-title"), "no related section on similarity failure");
});

/* ---------------- viewTool mount ---------------- */

test("mount: builds the force graph when an ego graph is present", async () => {
	h.getTool.mockResolvedValue(toolFixture("g", { title: "G" }));
	h.egoGraph.mockResolvedValue({ nodes: [{ id: "g" }, { id: "a" }, { id: "b" }], edges: [] });
	h.forceGraph.mockReturnValue({ handle: true });
	const r = await tool.viewTool("g");
	await mountedDetailHtml(r, "g");
	assert.ok(h.forceGraph.mock.calls.length > 0);
	const [target, ego, opts] = h.forceGraph.mock.calls.at(-1);
	assert.equal(target.id, "ego-canvas");
	assert.deepEqual(ego.nodes.length, 3);
	assert.equal(opts.height, 320);
	assert.equal(opts.onSelect, h.openQuickView);
	assert.deepEqual(target.forceGraphHandle, { handle: true });
});

test("mount: no ego graph → force graph not built", async () => {
	h.getTool.mockResolvedValue(toolFixture("g2", { title: "G2" }));
	h.egoGraph.mockResolvedValue({ nodes: [{ id: "g2" }], edges: [] });
	const r = await tool.viewTool("g2");
	document.body.innerHTML = r.html;
	r.mount();
	assert.equal(h.forceGraph.mock.calls.length, 0);
});

/* ---------------- viewToolHistory ---------------- */

test("viewToolHistory with live + demo revisions", async () => {
	h.getTool.mockResolvedValue(toolFixture("hist", { title: "Hist Tool" }));
	h.demoRevisionsFor.mockReturnValue([
		{ id: "d1", user: { username: "Demo User" }, timestamp: "2026-02-02T00:00:00Z", comment: "demo edit" }
	]);
	h.apiGet.mockResolvedValue({
		results: [{ id: 99, user: { username: "Live User" }, timestamp: "2026-01-01T00:00:00Z", comment: "" }]
	});
	const r = await tool.viewToolHistory("hist");
	assert.equal(r.title, "History: Hist Tool — Toolhub");
	expect("history", r.html);
});

test("viewToolHistory revisions apiGet rejects → demo only", async () => {
	h.getTool.mockResolvedValue(toolFixture("hist2", { title: "Hist2" }));
	h.demoRevisionsFor.mockReturnValue([{ id: "d1", user: null, timestamp: "2026-02-02T00:00:00Z", comment: "" }]);
	h.apiGet.mockRejectedValue(new Error("down"));
	const r = await tool.viewToolHistory("hist2");
	assert.ok(r.html.includes("system</strong>"), "null user falls back to system");
});

test("viewToolHistory: an unreadable history says so instead of claiming there is none", async () => {
	// The replica answers 503 for any tool whose history no job has warmed, and
	// the view used to render that as "No revisions recorded." -- a statement
	// about the tool, made from a fact about the cache.
	h.getTool.mockResolvedValue(toolFixture("cold", { title: "Cold" }));
	h.demoRevisionsFor.mockReturnValue([]);
	h.apiGet.mockRejectedValue(new Error("local replica entry unavailable"));

	const r = await tool.viewToolHistory("cold");

	assert.ok(r.html.includes("isn't available right now"), r.html);
	assert.ok(!r.html.includes("No revisions recorded."), "an unreadable history is not an empty one");
});

test("viewToolHistory: a tool that genuinely has no revisions still says so", async () => {
	h.getTool.mockResolvedValue(toolFixture("fresh", { title: "Fresh" }));
	h.demoRevisionsFor.mockReturnValue([]);
	h.apiGet.mockResolvedValue({ results: [] });

	const r = await tool.viewToolHistory("fresh");

	assert.ok(r.html.includes("No revisions recorded."), r.html);
});

test("viewToolHistory no tool + no revisions → viewNotFound", async () => {
	h.getTool.mockResolvedValue(null);
	h.demoRevisionsFor.mockReturnValue([]);
	h.apiGet.mockResolvedValue({ results: [] });
	const r = await tool.viewToolHistory("ghost");
	const { viewNotFound } = await import("../../public_html/views/static.js");
	assert.deepEqual(r, viewNotFound());
});

/* ---------------- viewToolDiff ---------------- */

test("viewToolDiff renders each patch operation as a readable field change", async () => {
	h.apiGet.mockResolvedValue({
		original: { id: 10, user: { username: "Nux" }, timestamp: "2026-08-27T12:00:00Z", comment: "before" },
		result: { id: 11, user: { username: "Toolhub" }, timestamp: "2026-08-27T20:00:00Z", comment: "after" },
		operations: [
			{ op: "replace", path: "/title", value: "Authors of a page" },
			{ op: "remove", path: "/keywords/1" },
			{ op: "add", path: "/author/0/name", value: "Maciej Jaros" },
			{ op: "move", from: "/keywords/1", path: "/keywords/0" },
			{ op: "copy", from: "/url", path: "/source" },
			{ op: "test", path: "", value: { title: "<example>" } },
			{ op: "custom", path: "/description" }
		]
	});

	const r = await tool.viewToolDiff("toolforge-authors", "10", "11");

	assert.ok(r.html.includes("Authors of a page"), "shows the new value");
	assert.ok(r.html.includes("Changed"), "replace reads as Changed");
	assert.ok(r.html.includes("Removed"), "remove reads as Removed");
	assert.ok(r.html.includes("Added"), "add reads as Added");
	// A JSON Pointer index is a position in a repeated field, and the page counts from one.
	assert.ok(r.html.includes("keywords › item 2"), r.html);
	assert.ok(r.html.includes("author › item 1 › name"), r.html);
	assert.ok(r.html.includes("Nux") && r.html.includes("Toolhub"), "both revision bylines");
	const template = document.createElement("template");
	template.innerHTML = r.html;
	const rows = [...template.content.querySelectorAll(".tool-diff tbody tr")];
	assert.deepEqual(
		rows.slice(3).map((row) => Array.from(row.querySelectorAll("td"), (cell) => cell.textContent.trim())),
		[
			["Moved", "keywords › item 1", ""],
			["Copied", "source", ""],
			["Checked", "whole record", '{\n "title": "<example>"\n}'],
			["custom", "description", ""]
		]
	);
	assert.equal(rows[5].querySelector(".tool-diff__value").children.length, 0);
});

test("viewToolDiff asks the replica for the diff of exactly the two revisions routed to it", async () => {
	h.apiGet.mockResolvedValue({ operations: [] });

	await tool.viewToolDiff("my tool/x", "10", "11");

	assert.equal(h.apiGet.mock.calls[0][0], "/tools/my%20tool%2Fx/revisions/10/diff/11/");
});

test("viewToolDiff: an unavailable comparison is not reported as an unchanged one", async () => {
	// The replica answers 503 for any diff no job has warmed. "No changes" is a
	// real answer upstream can give, so the two must never render the same.
	h.apiGet.mockRejectedValue(new Error("local replica entry unavailable"));

	const r = await tool.viewToolDiff("cold", "1", "2");

	assert.ok(r.html.includes("isn't available from the local replica"), r.html);
	assert.ok(!r.html.includes("no field changes"), "a miss is not an empty patch");
});

test("viewToolDiff: an empty patch says the revisions changed no fields", async () => {
	h.apiGet.mockResolvedValue({ operations: [] });

	const r = await tool.viewToolDiff("quiet", "1", "2");

	assert.ok(r.html.includes("no field changes"), r.html);
	assert.ok(!r.html.includes("isn't available"), r.html);
});

test("viewToolHistory links each revision with a parent to its own diff", async () => {
	h.getTool.mockResolvedValue(toolFixture("linked", { title: "Linked" }));
	h.demoRevisionsFor.mockReturnValue([]);
	h.apiGet.mockResolvedValue({
		results: [
			{ id: 99, parent_id: 98, user: { username: "U" }, timestamp: "2026-01-02T00:00:00Z", comment: "" },
			{ id: 98, user: { username: "U" }, timestamp: "2026-01-01T00:00:00Z", comment: "" }
		]
	});

	const r = await tool.viewToolHistory("linked");

	assert.ok(r.html.includes("/tools/linked/history/98/99"), "the edit links parent → child");
	// The first revision of a tool has no parent, so it has nothing to compare against.
	assert.equal(r.html.match(/feed__diff/g).length, 1, r.html);
});

test("viewToolHistory no tool but revisions exist → title from revision content_title", async () => {
	h.getTool.mockResolvedValue(null);
	h.demoRevisionsFor.mockReturnValue([]);
	h.apiGet.mockResolvedValue({
		results: [{ id: 1, content_title: "Recovered Title", timestamp: "2026-01-01T00:00:00Z" }]
	});
	const r = await tool.viewToolHistory("recovered");
	assert.equal(r.title, "History: Recovered Title — Toolhub");
});

test("viewToolHistory no tool, no content_title → falls back to name", async () => {
	h.getTool.mockResolvedValue(null);
	h.demoRevisionsFor.mockReturnValue([]);
	h.apiGet.mockResolvedValue({ results: [{ id: 1, timestamp: "2026-01-01T00:00:00Z" }] });
	const r = await tool.viewToolHistory("the-name");
	assert.equal(r.title, "History: the-name — Toolhub");
});

test("viewToolHistory empty rows still renders the no-revisions placeholder", async () => {
	h.getTool.mockResolvedValue(toolFixture("hist3", { title: "Hist3" }));
	h.demoRevisionsFor.mockReturnValue([]);
	h.apiGet.mockResolvedValue({ results: [] });
	const r = await tool.viewToolHistory("hist3");
	assert.ok(r.html.includes("No revisions recorded."));
});

/* ---------------- viewToolDiff titles ---------------- */

test("viewToolDiff titles from INDEX when the tool is known", async () => {
	const { INDEX } = await import("../../public_html/lib/core/api.js");
	INDEX["diff-tool"] = toolFixture("diff-tool", { title: "Diff Tool" });
	h.apiGet.mockResolvedValue({ operations: [] });
	const r = await tool.viewToolDiff("diff-tool", "1", "2");
	assert.equal(r.title, "Comparing revisions: Diff Tool — Toolhub");
	assert.ok(r.html.includes("Revision diff"));
	assert.ok(r.html.includes('<strong dir="auto">Diff Tool</strong>'));
	delete INDEX["diff-tool"];
});

test("viewToolDiff without a tool in INDEX → falls back to name", async () => {
	h.apiGet.mockResolvedValue({ operations: [] });
	const r = await tool.viewToolDiff("unknown-tool", "1", "2");
	assert.ok(r.html.includes('<strong dir="auto">unknown-tool</strong>'), r.html);
});

/* ---------------- helper edge cases ---------------- */

test("viewTool(null): not-found renders an empty raw name", async () => {
	h.getTool.mockResolvedValue(null);
	const r = await tool.viewTool(null);
	assert.ok(r.html.includes("<code></code>"), "empty code element for null name");
	assert.ok(r.html.includes('Search for ""'), "empty quoted name");
	assert.ok(r.html.includes('href="/search?q="'), "empty search query");
});

test("authorEntries: reversed authorObjs use find(), and a missing author falls back to {name}", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("auth", {
			title: "Auth",
			authors: ["Alpha", "Bravo", "Gamma"],
			authorObjs: [
				{ name: "Bravo", url: "https://b.example", wikiUsername: null },
				{ name: "Alpha", url: "https://a.example", wikiUsername: null }
				// Gamma intentionally absent → falls back to { name } with no profile
			]
		})
	);
	const r = await tool.viewTool("auth");
	// Alpha resolved via find() → external link to a.example
	assert.ok(r.html.includes('<span dir="auto">Alpha</span><a class="author-ref__external" href="https://a.example"'));
	// Bravo → b.example
	assert.ok(r.html.includes('<span dir="auto">Bravo</span><a class="author-ref__external" href="https://b.example"'));
	// Gamma → no authorObj → no external link
	assert.ok(r.html.includes('<span dir="auto">Gamma</span></span>'), "gamma has no external link");
});

test("tool authors and maintainers link to canonical people slugs through observed relationship names", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("person-links", {
			title: "Person links",
			authors: ["Ada Lovelace"],
			authorObjs: [{ name: "Ada Lovelace", url: null, wikiUsername: null }]
		})
	);
	h.backendGetJson.mockImplementation((path) =>
		Promise.resolve(
			path.includes("/v1/people/tools/")
				? {
						people: [
							{
								id: "person-42",
								slug: "ada-lovelace-0042",
								displayName: "Ada",
								identifiers: [{ namespace: "toolhub_username", value: "Ada" }],
								relationships: [
									{ type: "author", evidence: [{ observedName: "Ada Lovelace" }] },
									{ type: "maintainer", evidence: [{ observedName: "Ada" }] }
								]
							}
						]
					}
				: { thanks: {}, usage30d: {}, health: {} }
		)
	);

	const result = await tool.viewTool("person-links");
	assert.equal(result.html.match(/href="\/people\/ada-lovelace-0042"/g)?.length, 2);
});

test("tool maintainer panel separates verified, stale, and unresolved relationships", async () => {
	h.getTool.mockResolvedValue(toolFixture("trust-maintainers", { title: "Trust maintainers" }));
	h.backendGetJson.mockImplementation((path) =>
		Promise.resolve(
			path.includes("/v1/people/tools/")
				? {
						people: [
							{
								id: "verified-person",
								displayName: "Verified User",
								relationships: [
									{
										type: "maintainer",
										status: "verified",
										confidence: 95,
										evidenceCount: 1,
										evidence: [
											{
												source: "toolforge_toolsadmin",
												method: "toolforge_maintainer",
												status: "verified",
												checkedAt: "2026-08-05T12:00:00Z"
											}
										]
									}
								]
							},
							{
								id: "stale-person",
								displayName: "Previous User",
								relationships: [
									{
										type: "maintainer",
										status: "stale",
										confidence: 61,
										evidenceCount: 1,
										evidence: [{ method: "toolforge_maintainer", status: "verified" }]
									}
								]
							}
						],
						unresolvedAttributions: [
							{
								label: "Name Only",
								relationshipTypes: ["maintainer"],
								evidenceCount: 2,
								bestConfidence: 20
							}
						]
					}
				: { thanks: {}, usage30d: {}, health: {} }
		)
	);

	const result = await tool.viewTool("trust-maintainers");

	assert.match(result.html, /Maintainer relationships/);
	assert.match(result.html, /Verified current relationships/);
	assert.match(result.html, /Verified Toolforge maintainer/);
	assert.match(result.html, /Unverified or previous attributions/);
	assert.match(result.html, /Previous verification—renewal needed/);
	assert.match(result.html, /Name Only/);
	assert.match(result.html, /Identity unresolved/);
	assert.match(result.html, /Unverified attribution/);
	assert.match(result.html, /Last checked/);
});

test("authorEntries: falsy author names are filtered out", async () => {
	h.getTool.mockResolvedValue(toolFixture("af", { title: "AF", authors: ["Real", ""], authorObjs: [] }));
	const r = await tool.viewTool("af");
	// Canonical authors remain in the by-line and are not promoted into the maintainer panel.
	const refs = r.html.match(/class="author-ref"/g) || [];
	assert.equal(refs.length, 1, "only the non-empty author rendered in the author by-line");
});

test("author with a wiki username only gets a meta external link", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("aw", {
			title: "AW",
			authors: ["Wiki"],
			authorObjs: [{ name: "Wiki", url: null, wikiUsername: "WikiUser" }]
		})
	);
	const r = await tool.viewTool("aw");
	assert.ok(r.html.includes('href="https://meta.wikimedia.org/wiki/User:WikiUser"'));
});

test("sponsorLine: string sponsor renders a plain span", async () => {
	h.getTool.mockResolvedValue(toolFixture("sps", { title: "Sps", sponsor: "Plain Sponsor" }));
	const r = await tool.viewTool("sps");
	assert.ok(r.html.includes('<span dir="auto">Plain Sponsor</span>'));
});

test("sponsorEntry: url-only object uses the url as its label; empty entries drop out; multiple join with ', '", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("sp2", {
			title: "Sp2",
			sponsor: [{ url: "https://only.example" }, {}, "Second"]
		})
	);
	const r = await tool.viewTool("sp2");
	assert.ok(
		r.html.includes(
			'<a href="https://only.example" target="_blank" rel="noopener nofollow" dir="auto">https://only.example</a>'
		)
	);
	assert.ok(
		r.html.includes('https://only.example</a>, <span dir="auto">Second</span>'),
		"joined with ', ' and empty dropped"
	);
});

test("sponsorLine: empty sponsor list renders nothing", async () => {
	h.getTool.mockResolvedValue(toolFixture("sp3", { title: "Sp3", sponsor: [] }));
	const r = await tool.viewTool("sp3");
	assert.ok(!r.html.includes("toolpage__sponsor"));
});

test("replacementNote: object with title (no name) is used", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("rt", { title: "RT", deprecated: true, replacedBy: { title: "By Title" } })
	);
	const r = await tool.viewTool("rt");
	assert.ok(r.html.includes('Replaced by <a href="/tools/By%20Title" dir="auto">By Title</a>'));
});

test("replacementNote: object with neither name nor title → no notice", async () => {
	h.getTool.mockResolvedValue(toolFixture("rt2", { title: "RT2", deprecated: true, replacedBy: { foo: 1 } }));
	const r = await tool.viewTool("rt2");
	assert.ok(!r.html.includes("toolpage__notice"));
	// replacementNote must return "" (inject nothing), not the mutated sentinel
	assert.ok(!r.html.includes("Stryker"), "no stray replacement text");
	assert.ok(!r.html.includes("Replaced by"));
});

test("replacementNote: http (not https) replacement URL is treated as an external link", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("rt3", { title: "RT3", deprecated: true, replacedBy: "http://insecure.example/new" })
	);
	const r = await tool.viewTool("rt3");
	assert.ok(r.html.includes('Replaced by <a href="http://insecure.example/new" target="_blank"'));
});

test("replacementNote: embedded (non-anchored) URL is NOT treated as external", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("rt4", { title: "RT4", deprecated: true, replacedBy: "see https://evil.example" })
	);
	const r = await tool.viewTool("rt4");
	// `/^https?:\/\//` requires the URL at the start; "see https://…" → internal toolHref link
	assert.ok(r.html.includes('Replaced by <a href="/tools/see%20https%3A%2F%2Fevil.example"'));
});

test("wikidataChip trims surrounding whitespace from the qid", async () => {
	h.getTool.mockResolvedValue(toolFixture("wd", { title: "WD", wikidata: "  Q9  " }));
	const r = await tool.viewTool("wd");
	assert.ok(r.html.includes("/wiki/Q9"), "qid trimmed");
	assert.ok(r.html.includes('<span dir="auto">Q9</span>'));
});

test("metaItem Audiences joins multiple values with ', '", async () => {
	h.getTool.mockResolvedValue(toolFixture("aud", { title: "Aud", audiences: ["editors", "admins"] }));
	const r = await tool.viewTool("aud");
	assert.ok(r.html.includes('<div class="meta__v" dir="auto">editors, admins</div>'));
});

test("viewTool with no links shows the no-links placeholder", async () => {
	h.getTool.mockResolvedValue(toolFixture("nolinks", { title: "No Links" }));
	const r = await tool.viewTool("nolinks");
	assert.ok(r.html.includes('<span class="meta__v">No links provided</span>'));
});

test("viewToolHistory requests the encoded revisions path with page_size 20", async () => {
	h.getTool.mockResolvedValue(toolFixture("h n", { title: "H N" }));
	h.apiGet.mockResolvedValue({ results: [] });
	await tool.viewToolHistory("h n");
	assert.deepEqual(h.apiGet.mock.calls[0], ["/tools/h%20n/revisions/", { page_size: "20" }]);
});

test("viewToolHistory {} response → uses the empty results fallback", async () => {
	h.getTool.mockResolvedValue(toolFixture("h5", { title: "H5" }));
	h.demoRevisionsFor.mockReturnValue([
		{ id: "d1", user: { username: "U" }, timestamp: "2026-01-01T00:00:00Z", comment: "" }
	]);
	h.apiGet.mockResolvedValue({}); // no results key → exercises `data.results || []`
	const r = await tool.viewToolHistory("h5");
	const rows = r.html.match(/<li>/g) || [];
	assert.equal(rows.length, 1, "only the demo revision row");
});

/* ---------------- more helper edges ---------------- */

test("authorEntries: duplicate names resolve by index, not by first match", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("dupauth", {
			title: "Dup Auth",
			authors: ["Same", "Same"],
			authorObjs: [
				{ name: "Same", url: "https://first.example", wikiUsername: null },
				{ name: "Same", url: "https://second.example", wikiUsername: null }
			]
		})
	);
	const r = await tool.viewTool("dupauth");
	// the second "Same" must use its positional record (second.example), not find()'s first hit
	assert.ok(r.html.includes("https://second.example"), "positional (byIndex) record used for the duplicate");
});

test("sponsorLine: a falsy (non-array) sponsor renders nothing", async () => {
	h.getTool.mockResolvedValue({ ...toolFixture("spn", { title: "SPN" }), sponsor: null });
	const r = await tool.viewTool("spn");
	assert.ok(!r.html.includes("toolpage__sponsor"), "null sponsor → no sponsor line");
});

test("replacementNote only renders for deprecated tools", async () => {
	h.getTool.mockResolvedValue(toolFixture("nd", { title: "ND", deprecated: false, replacedBy: "something" }));
	const r = await tool.viewTool("nd");
	assert.ok(!r.html.includes("toolpage__notice"), "non-deprecated tool shows no replacement notice");
});

test("Technology/Audiences meta show the em-dash when the arrays are absent", async () => {
	h.getTool.mockResolvedValue({
		...toolFixture("undef", { title: "Undef" }),
		technologyUsed: undefined,
		audiences: undefined
	});
	const r = await tool.viewTool("undef");
	assert.ok(r.html.includes('<div class="meta__k">Technology</div><div class="meta__v" dir="auto">—</div>'));
	assert.ok(r.html.includes('<div class="meta__k">Audiences</div><div class="meta__v" dir="auto">—</div>'));
});

test("viewToolHistory rejects → only the demo revisions remain (no fallback rows)", async () => {
	h.getTool.mockResolvedValue(toolFixture("h6", { title: "H6" }));
	h.demoRevisionsFor.mockReturnValue([
		{ id: "d1", user: { username: "U" }, timestamp: "2026-01-01T00:00:00Z", comment: "" }
	]);
	h.apiGet.mockRejectedValue(new Error("down"));
	const r = await tool.viewToolHistory("h6");
	const rows = r.html.match(/<li>/g) || [];
	assert.equal(rows.length, 1, "exactly the one demo revision");
});

test("sponsorEntry: a null entry in the sponsor list contributes nothing", async () => {
	h.getTool.mockResolvedValue({ ...toolFixture("spnull", { title: "SpNull" }), sponsor: [null] });
	const r = await tool.viewTool("spnull");
	assert.ok(!r.html.includes("toolpage__sponsor"), "null entry → no sponsor line");
});

test("viewTool starts the health summary read alongside the canonical fetch", async () => {
	const order = [];
	h.attachEvolvedSummaries.mockImplementation(async (tools, opts) => {
		order.push(opts?.graceMs === undefined ? "summary:attach" : "summary:cache-first");
		return tools;
	});
	h.getTool.mockImplementation(async () => {
		order.push("getTool");
		return toolFixture("minimal", { title: "Minimal Tool" });
	});

	await tool.viewTool("minimal");

	// The name comes from the route, so the summary read must not queue behind
	// the slower canonical fetch — otherwise the score cannot be in first paint.
	assert.deepEqual(order, ["summary:cache-first", "getTool", "summary:attach"]);
	assert.deepEqual(h.attachEvolvedSummaries.mock.calls[0][0], [{ name: "minimal" }]);
});

test("viewTool still renders when the health summary read fails", async () => {
	h.attachEvolvedSummaries.mockImplementation((tools, opts) =>
		opts?.graceMs === undefined ? Promise.resolve(tools) : Promise.reject(new Error("summaries down"))
	);
	h.getTool.mockResolvedValue(toolFixture("minimal", { title: "Minimal Tool" }));

	const r = await tool.viewTool("minimal");

	// An additive read that fails degrades to a scoreless page, never a blank one.
	assert.equal(r.title, "Minimal Tool — Toolhub");
	assert.ok(r.html.includes('<h1 class="toolpage__title" dir="auto">Minimal Tool</h1>'));
});

// Provenance rows are one value each, not one source's whole answer. The two
// tests below are the two populations that distinction separates, and both
// fixtures are copied from what /v1/catalog/tools/<name>/projection/ actually
// returned on 2026-08-23 rather than invented here.
const UNION_PROJECTION = {
	provenance: {
		technology_used: [
			{ value: "python", source: "official_toolhub", effective: true },
			{ value: "flask", source: "official_toolhub", effective: true },
			{ value: "Python", source: "repository_analysis", effective: true },
			{ value: "JavaScript", source: "repository_analysis", effective: true },
			{ value: "Flask", source: "repository_analysis", effective: true }
		],
		for_wikis: [
			{ value: "commons.wikimedia.org", source: "official_toolhub", effective: true },
			{ value: "commonswiki", source: "repository_analysis", effective: true },
			{ value: "wikidatawiki", source: "repository_analysis", effective: true }
		]
	}
};

const OVERRULED_PROJECTION = {
	provenance: {
		tool_type: [
			{ value: "other", source: "official_toolhub", effective: true },
			{ value: "web app", source: "repository_analysis", effective: false, valid: true }
		]
	}
};

test("viewTool does not call a unioned field a contradiction", async () => {
	h.getTool.mockResolvedValue(toolFixture("isa", { title: "ISA", catalogProjection: UNION_PROJECTION }));

	const r = await tool.viewTool("isa");

	// Eight technologies and eleven wikis is what one agreeing tool looks like:
	// every row is effective, so nothing was overruled and nothing disagreed.
	assert.ok(r.html.includes("Technologies"));
	assert.ok(r.html.includes("Wikimedia projects"));
	assert.ok(!r.html.includes("sources disagree"));
});

test("viewTool still reports a source whose valid evidence was left out", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("codemirror", { title: "CodeMirror", catalogProjection: OVERRULED_PROJECTION })
	);

	const r = await tool.viewTool("codemirror");

	// mwext-codemirror: repository analysis says `web app`, the effective type
	// is `other`, and that evidence was kept and judged valid. Losing this
	// warning is the cost of the fix above, so it is asserted separately.
	assert.ok(r.html.includes("sources disagree"));
});

test("viewTool shows the whole repository record beside the field evidence", async () => {
	h.getTool.mockResolvedValue(toolFixture("repodata", { title: "Repo Data" }));
	h.attachEvolvedSummaries.mockImplementation(async (tools) => {
		tools[0].evolvedSummary = {
			health: {
				sourceHealth: {
					repository: {
						provider: "github",
						url: "https://github.com/example/repo",
						branch: "main",
						defaultBranch: "main",
						commitSha: "0123456789abcdef",
						lastCommitAt: "2026-07-29T12:00:00Z",
						lastCommitAgeDays: 21,
						commitCount: 412,
						contributorCount: 7,
						archived: false,
						dirty: false,
						analyzedAt: "2026-08-22T06:04:17Z"
					}
				}
			}
		};
		return tools;
	});
	const r = await tool.viewTool("repodata");
	assert.ok(r.html.includes("Repository data"));
	for (const label of [
		"Provider",
		"Repository URL",
		"Analyzed branch",
		"Default branch",
		"Analyzed commit",
		"Last commit",
		"Days since last commit",
		"Commits",
		"Contributors",
		"Archived by the host",
		"Analyzed"
	]) {
		assert.ok(r.html.includes(label), `missing repository field: ${label}`);
	}
	assert.ok(r.html.includes("412"), "commit count is rendered");
	// `archived: false` is a fact the host reported; `dirty: false` is the
	// scanner describing its own fresh clone, so only the first is worth a line.
	assert.ok(r.html.includes("Archived by the host</strong> · no"));
	assert.ok(!r.html.includes("Uncommitted changes"));
});

test("viewTool omits repository fields the host never reported", async () => {
	h.getTool.mockResolvedValue(toolFixture("gerrit-tool", { title: "Gerrit Tool" }));
	h.attachEvolvedSummaries.mockImplementation(async (tools) => {
		tools[0].evolvedSummary = {
			health: { sourceHealth: { repository: { provider: "gerrit-wikimedia", branch: "master" } } }
		};
		return tools;
	});
	const r = await tool.viewTool("gerrit-tool");
	assert.ok(r.html.includes("Repository data"));
	// Gerrit publishes no counts at all, and a rendered zero would read as a
	// measurement rather than as a silence.
	assert.ok(!r.html.includes("Contributors"));
	assert.ok(!r.html.includes("Commits"));
});

test("viewTool renders repository data for a tool with no catalog provenance", async () => {
	h.getTool.mockResolvedValue(toolFixture("noprov", { title: "No Prov", catalogProjection: null }));
	h.attachEvolvedSummaries.mockImplementation(async (tools) => {
		tools[0].evolvedSummary = { health: { sourceHealth: { repository: { provider: "gitlab" } } } };
		return tools;
	});
	const r = await tool.viewTool("noprov");
	assert.ok(r.html.includes("Metadata evidence"));
	assert.ok(r.html.includes("Repository data"));
});

test("viewTool shows the version beside each technology the source declared one for", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("versioned", { title: "Versioned", technologyUsed: ["Flask", "python", "JavaScript"] })
	);
	h.attachEvolvedSummaries.mockImplementation(async (tools) => {
		tools[0].evolvedSummary = {
			health: {
				sourceHealth: {
					technologies: [
						{ value: "Flask", label: "Flask", version: "3.0.2", spec: "==3.0.2" },
						// The catalog spells this one lowercase; the analyzer does not.
						{ value: "Python", label: "Python", spec: ">=3.11" }
					]
				}
			}
		};
		return tools;
	});
	const r = await tool.viewTool("versioned");
	assert.ok(r.html.includes("Flask 3.0.2"));
	assert.ok(r.html.includes("python &gt;=3.11"));
	// Nothing declared a JavaScript version, so it stays the bare name.
	assert.ok(r.html.includes("JavaScript"));
	assert.ok(!r.html.includes("JavaScript "));
});

test("viewTool leaves the technology names alone when no source analysis ran", async () => {
	h.getTool.mockResolvedValue(toolFixture("plain", { title: "Plain", technologyUsed: ["Flask"] }));
	h.attachEvolvedSummaries.mockImplementation(async (tools) => {
		tools[0].evolvedSummary = { health: { sourceHealth: { repository: { provider: "github" } } } };
		return tools;
	});
	const r = await tool.viewTool("plain");
	assert.ok(r.html.includes("Flask"));
	assert.ok(!r.html.includes("Flask 3"));
});

test("viewTool prints a creation date when the record carries one", async () => {
	h.getTool.mockResolvedValue(toolFixture("dated", { created: "2009-04-12T18:30:00Z" }));
	const r = await tool.viewTool("dated");
	assert.ok(r.html.includes('<time class="toolpage__when" datetime="2009-04-12T18:30:00.000Z"'));
	assert.ok(r.html.includes("Created April 12, 2009"));
});

test("viewTool says nothing about creation for a record nothing has dated", async () => {
	h.getTool.mockResolvedValue(toolFixture("undated", { created: null }));
	const r = await tool.viewTool("undated");
	assert.ok(!r.html.includes("Created "));
});

test("viewTool distinguishes a wiki first revision from a catalog registration", async () => {
	// The same chip makes two different claims, and only the tooltip says which:
	// a gadget from 2007 predates Toolhub itself, so calling that a catalog
	// record would be plainly wrong.
	h.getTool.mockResolvedValue(toolFixture("hotcat", { created: "2007-03-11T12:00:00Z", toolType: "gadget" }));
	const gadget = await tool.viewTool("hotcat");
	assert.ok(gadget.html.includes('title="First revision of this page on the wiki: 2007-03-11T12:00:00.000Z"'));

	h.getTool.mockResolvedValue(toolFixture("registered", { created: "2019-03-04T11:00:00Z", toolType: "web app" }));
	const registered = await tool.viewTool("registered");
	assert.ok(registered.html.includes('title="Toolhub catalog record created: 2019-03-04T11:00:00.000Z"'));
});

test("viewTool ignores a creation date it cannot read rather than printing an invalid one", async () => {
	h.getTool.mockResolvedValue(toolFixture("garbled", { created: "00000000-0000000009919" }));
	const r = await tool.viewTool("garbled");
	assert.ok(!r.html.includes("Created "));
	assert.ok(!r.html.includes("Invalid Date"));
});

/* The listing checklist grades a record against what a maintainer could have
   filled in, and about 3,800 catalogued pages have no maintainer to address:
   a person's skin file, a copy of somebody else's library, one tool's saved
   settings. Each was being shown a meter and a list of unfixable omissions. */
test("viewTool replaces the listing checklist on a page that is not a tool", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("skinfile", { title: "monobook.js", catalogProjection: { shape: "skin-config" } })
	);
	const r = await tool.viewTool("skinfile");
	assert.ok(!r.html.includes("Listing completeness"));
	assert.ok(!r.html.includes("complete-list"));
	assert.ok(r.html.includes("About this page"));
	assert.ok(r.html.includes("A personal skin configuration page rather than a listed tool."));
});

test("viewTool names each kind of non-tool page in its own words", async () => {
	const expected = {
		"tool-settings": "One tool&#39;s saved settings rather than a tool of its own.",
		"vendored-library": "A copy of a library that is maintained elsewhere.",
		component: "Part of another script rather than a tool of its own."
	};
	for (const [shape, note] of Object.entries(expected)) {
		h.getTool.mockResolvedValue(toolFixture("p", { title: "P", catalogProjection: { shape } }));
		const r = await tool.viewTool("p");
		assert.ok(r.html.includes(note), `${shape} should say: ${note}`);
	}
});

test("viewTool keeps the checklist for a real tool and for an unclassified one", async () => {
	for (const projection of [{ shape: "" }, {}, null]) {
		h.getTool.mockResolvedValue(toolFixture("real", { title: "Real", catalogProjection: projection }));
		const r = await tool.viewTool("real");
		assert.ok(r.html.includes("Listing completeness"), `shape ${JSON.stringify(projection)}`);
		assert.ok(!r.html.includes("About this page"));
	}
});

/* Audiences are inferred for the 51,266 gadgets and user scripts that carry
   none of their own, at a measured 0.87 precision -- so roughly one published
   value in eight is wrong. Every other derived row in this block says where it
   came from; this one shipped saying nothing, which is the one thing the mark
   exists to prevent. A per-field mark is right here where keywords need a
   per-value one: `_assemble` only lets inference extend a non-empty list for
   `keywords`, so an inferred audience is always the whole field. */
test("viewTool says where an inferred audience came from", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("gad", {
			title: "AncreTitres",
			audiences: ["reader", "editor"],
			catalogProjection: {
				provenance: {
					audiences: [
						{ value: "reader", source: "llm_inference", lane: "gadget", effective: true },
						{ value: "editor", source: "llm_inference", lane: "gadget", effective: true }
					]
				}
			}
		})
	);
	const r = await tool.viewTool("gad");
	const row = r.html.slice(r.html.indexOf("Audiences"));
	assert.match(row.slice(0, 400), /source-mark/);
	assert.match(row.slice(0, 400), /gadget&#39;s own description/);
});

test("viewTool leaves an audience a maintainer set unmarked", async () => {
	h.getTool.mockResolvedValue(
		toolFixture("real", {
			title: "Real",
			audiences: ["editor"],
			catalogProjection: {
				provenance: { audiences: [{ value: "editor", source: "official_toolhub", effective: true }] }
			}
		})
	);
	const r = await tool.viewTool("real");
	const row = r.html.slice(r.html.indexOf("Audiences"), r.html.indexOf("Audiences") + 300);
	assert.doesNotMatch(row, /source-mark/);
});

/* ---- Every derived detail says it is derived ------------------------------
   Four defects of one shape shipped before this test existed: keywords
   rendering unmarked, the gadget tooltip naming source code that was never
   read, the audiences row rendering unmarked, and the licence row still doing
   so. The data was right every time; what was missing was the sentence beside
   it, and each was found by opening the page rather than by a test.

   So the check is on the page. Every row in the Details block is declared here
   as either backed by a projection field -- in which case a derived value must
   carry a mark -- or as not coming from the projection at all. A row that is
   neither fails the last test in this block, which is what stops the next
   field being added without anybody deciding which it is. */
const DETAIL_ROW_FIELDS = {
	Type: "tool_type",
	License: "license",
	"Works on": "for_wikis",
	Technology: "technology_used",
	Audiences: "audiences",
	Tasks: "tasks",
	"Content types": "content_types",
	"Subject domains": "subject_domains",
	// Not in the projection's provenance at all: `ui_languages` is read straight
	// off the Toolhub record, so there is no derived source to disclose.
	"Interface languages": null
};

/** Render the tool page with every provenance-carrying field credited to one source. */
async function renderWithDerivedProvenance(source = "wiki_gadget_definition") {
	const fields = Object.values(DETAIL_ROW_FIELDS).filter(Boolean);
	const provenance = Object.fromEntries(fields.map((field) => [field, [{ value: "x", source, effective: true }]]));
	h.getTool.mockResolvedValue(
		toolFixture("derived", {
			title: "Derived",
			toolType: "gadget",
			license: "CC-BY-SA-3.0",
			forWikis: ["fr.wikipedia.org"],
			technologyUsed: ["JavaScript"],
			audiences: ["editor"],
			uiLanguages: ["en"],
			catalogProjection: { provenance }
		})
	);
	const rendered = await tool.viewTool("derived");
	return rendered.html;
}

/** Return each Details row as `{ label, marked }`, in page order. */
function detailRows(html) {
	const rows = [];
	// The label is captured as text rather than stripped of markup afterwards.
	// Removing tags with a regex is incomplete sanitisation -- `<scr<script>ipt>`
	// survives it -- and CodeQL is right to flag the pattern even in a test.
	// These labels are plain `t()` strings, so a label that ever contained
	// markup should fail this match and be looked at, not quietly cleaned up.
	const re = /<div class="meta__k">([^<]*)<\/div><div class="meta__v"[^>]*>(.*?)<\/div>/gs;
	for (const match of html.matchAll(re)) {
		rows.push({ label: match[1].trim(), marked: match[2].includes("source-mark") });
	}
	return rows;
}

test("every Details row backed by the projection says so when its value is derived", async () => {
	const rows = detailRows(await renderWithDerivedProvenance());
	const unmarked = rows.filter((row) => DETAIL_ROW_FIELDS[row.label] && !row.marked).map((row) => row.label);
	assert.deepEqual(unmarked, [], `derived values rendered with nothing saying so: ${unmarked.join(", ")}`);
});

test("a Details row the projection knows nothing about carries no mark", async () => {
	const rows = detailRows(await renderWithDerivedProvenance());
	const wrong = rows
		.filter((row) => row.label in DETAIL_ROW_FIELDS && DETAIL_ROW_FIELDS[row.label] === null && row.marked)
		.map((row) => row.label);
	// Marking everything is as misleading as marking nothing: the mark means
	// "not from a toolinfo.json", and a value that came from one must stay plain.
	assert.deepEqual(wrong, [], `marked without provenance to justify it: ${wrong.join(", ")}`);
});

test("a maintainer's own value is never marked, whatever the field", async () => {
	const rows = detailRows(await renderWithDerivedProvenance("official_toolhub"));
	const marked = rows.filter((row) => row.marked).map((row) => row.label);
	assert.deepEqual(marked, [], `Toolhub's own record marked as derived: ${marked.join(", ")}`);
});

test("every Details row is declared as either derived-markable or not from the projection", async () => {
	// The self-maintaining half. A row added to the block without an entry above
	// fails here, so the choice has to be made rather than defaulted to silence.
	const rows = detailRows(await renderWithDerivedProvenance());
	const undeclared = rows.map((row) => row.label).filter((label) => !(label in DETAIL_ROW_FIELDS));
	assert.deepEqual(undeclared, [], `Details rows nobody has classified: ${undeclared.join(", ")}`);
	assert.ok(rows.length >= Object.keys(DETAIL_ROW_FIELDS).length - 1, `only ${rows.length} rows rendered`);
});

/* ---- Every derived action link says it is derived -------------------------
   The Details gate above covers the `meta__k`/`meta__v` rows and nothing else,
   which is how `bugtracker_url` and `translate_url` came to render as bare
   buttons: they live in the Actions panel, a different shape of markup the
   check never looked at. `bugtracker_url` made that matter -- the talk-page
   venue derives one for every wiki-hosted tool, so the unmarked case went from
   rare to the common one.

   Same contract as the Details block: every link is declared here as backed by
   a projection field, in which case a derived value must carry a mark, or as
   not from the projection at all. */
const ACTION_LINK_FIELDS = {
	"Source code": "repository",
	"User docs": "user_docs_url",
	"Developer docs": "developer_docs_url",
	"Report a bug": "bugtracker_url",
	"Give feedback": "feedback_url",
	"Privacy policy": "privacy_policy_url",
	Translate: "translate_url",
	// Not a projected field: the API endpoint is read straight off the Toolhub
	// record, so there is no derived source to disclose.
	API: null
};

/** Render the Actions panel with every link present and one declared source. */
async function renderActionsWithProvenance(source = "wiki_talk_page") {
	const fields = Object.values(ACTION_LINK_FIELDS).filter(Boolean);
	const provenance = Object.fromEntries(fields.map((field) => [field, [{ value: "x", source, effective: true }]]));
	h.getTool.mockResolvedValue(
		toolFixture("acted", {
			title: "Acted",
			repository: "https://github.com/example/acted",
			apiUrl: "https://example.org/acted/api",
			userDocs: "https://example.org/acted/docs",
			devDocs: "https://example.org/acted/dev",
			bugtracker: "https://en.wikipedia.org/wiki/User_talk:Alice/foo.js",
			feedback: "https://example.org/acted/feedback",
			privacyPolicy: "https://example.org/acted/privacy",
			translate: "https://translatewiki.net/acted",
			catalogProjection: { provenance }
		})
	);
	const rendered = await tool.viewTool("acted");
	return rendered.html;
}

/** Return each Actions-panel link as `{ label, marked }`, in page order. */
function actionLinks(html) {
	const open = html.indexOf('<div class="toolpage__actions">');
	assert.notEqual(open, -1, "the Actions panel did not render");
	const block = html.slice(open, html.indexOf("</div>", open));
	// Label text is captured rather than stripped, for the reason given above
	// `detailRows`: removing tags with a regex is incomplete sanitisation.
	// Each anchor's trailing siblings up to the next one carry its mark.
	return [...block.matchAll(/<\/svg>\s*([^<]*)<\/a>([\s\S]*?)(?=<a\b|$)/g)].map((match) => ({
		label: match[1].trim(),
		marked: match[2].includes("source-mark")
	}));
}

test("every Actions link backed by the projection says so when its value is derived", async () => {
	const links = actionLinks(await renderActionsWithProvenance());
	const unmarked = links.filter((link) => ACTION_LINK_FIELDS[link.label] && !link.marked).map((link) => link.label);
	assert.deepEqual(unmarked, [], `derived links rendered with nothing saying so: ${unmarked.join(", ")}`);
});

test("an Actions link the projection knows nothing about carries no mark", async () => {
	const links = actionLinks(await renderActionsWithProvenance());
	const wrong = links
		.filter((link) => link.label in ACTION_LINK_FIELDS && ACTION_LINK_FIELDS[link.label] === null && link.marked)
		.map((link) => link.label);
	assert.deepEqual(wrong, [], `marked without provenance to justify it: ${wrong.join(", ")}`);
});

test("a maintainer's own link is never marked, whatever the field", async () => {
	const links = actionLinks(await renderActionsWithProvenance("official_toolhub"));
	const marked = links.filter((link) => link.marked).map((link) => link.label);
	assert.deepEqual(marked, [], `Toolhub's own record marked as derived: ${marked.join(", ")}`);
});

test("every Actions link is declared as either derived-markable or not from the projection", async () => {
	const links = actionLinks(await renderActionsWithProvenance());
	const undeclared = links.map((link) => link.label).filter((label) => !(label in ACTION_LINK_FIELDS));
	assert.deepEqual(undeclared, [], `Actions links nobody has classified: ${undeclared.join(", ")}`);
	assert.equal(links.length, Object.keys(ACTION_LINK_FIELDS).length);
});
