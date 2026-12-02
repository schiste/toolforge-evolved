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
	backendGetJson: vi.fn(),
	clearApiCache: vi.fn(),
	getToolsByName: vi.fn(),
	paginate: vi.fn(),
	navigateTo: vi.fn(),
	officialWrite: vi.fn(),
	officialWriteAvailable: vi.fn(),
	demoLists: vi.fn(),
	demoListGet: vi.fn(),
	isDemoListId: vi.fn(),
	demoListNew: vi.fn(),
	demoListSave: vi.fn(),
	demoListDelete: vi.fn(),
	favNames: vi.fn()
}));

vi.mock("../../public_html/lib/core/api.js", async (orig) => {
	const actual = await orig();
	return {
		...actual,
		apiGet: h.apiGet,
		backendGetJson: h.backendGetJson,
		clearApiCache: h.clearApiCache,
		getToolsByName: h.getToolsByName,
		paginate: h.paginate
	};
});
vi.mock("../../public_html/lib/core/routing.js", async (orig) => {
	const actual = await orig();
	return { ...actual, navigateTo: h.navigateTo };
});
vi.mock("../../public_html/lib/core/serversync.js", async (orig) => {
	const actual = await orig();
	return {
		...actual,
		officialWrite: h.officialWrite,
		officialWriteAvailable: h.officialWriteAvailable
	};
});
vi.mock("../../public_html/lib/core/i18n.js", async (orig) => {
	const actual = await orig();
	return {
		...actual,
		updatedTimeTag: (iso, cls) => `<u|${iso ?? ""}|${cls ?? ""}>`,
		timeTag: (iso, cls, text) => `<t|${iso ?? ""}|${cls ?? ""}|${text ?? ""}>`
	};
});
vi.mock("../../public_html/lib/core/store.js", async (orig) => {
	const actual = await orig();
	return {
		...actual,
		demoLists: h.demoLists,
		demoListGet: h.demoListGet,
		isDemoListId: h.isDemoListId,
		demoListNew: h.demoListNew,
		demoListSave: h.demoListSave,
		demoListDelete: h.demoListDelete,
		favNames: h.favNames
	};
});

const { applyExp, setServerUser } = await import("../../public_html/lib/core/session.js");
const { ApiError } = await import("../../public_html/lib/core/api.js");
const lists = await import("../../public_html/views/lists.js");
const { viewNotFound } = await import("../../public_html/views/static.js");

function localFallbackResponse(lastError, local = {}) {
	const toolhubResponse = { message: lastError };
	return {
		result: "local_fallback",
		syncStatus: "local_fallback",
		lastError,
		toolhubResponse,
		local: {
			source: "local",
			syncStatus: "local_fallback",
			lastError,
			toolhubResponse,
			...local
		}
	};
}

const S = {
	detail_demo: `
	<div class="container page">
		<a class="back" href="/lists">← All lists</a>
		<div class="section-head"><h1 class="page__title" dir="auto">Demo List <span class="sync-badge sync-badge--local-draft">Saved locally</span> <span class="lcard__count">2 tools</span></h1><a class="btn btn--outline btn--md" href="/lists/demo-1/edit"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="m15.765 7.875-8.483 8.484a1 1 0 01-.253.184l-4.214 2.15-1.357-1.33L3.58 13.12q.073-.145.188-.26l8.48-8.48zm3.534-3.532-2.12 2.118-3.517-3.496 2.13-2.13z"/></svg> Edit list</a></div>
		<div class="prose page__intro" dir="auto">demo desc</div>
		<ul class="card-grid grid-tools" role="list"><li>
	<article class="tcard tcard--health-unknown" data-tool="alpha">
		<div class="tcard__topline"><span class="tcard__meta" dir="auto">Any wiki</span><span class="tcard__topmeta"><u|2026-01-01T00:00:00Z|tcard__when><button class="favbtn favbtn--sm favbtn--bare" type="button" data-fav="alpha" aria-pressed="false" aria-label="Save to favorites"><span class="favbtn__ic" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M12.744 6.793H18.5l.607 1.795-4.7 3.589 1.802 5.828-1.563 1.09L10 15.545l-4.646 3.55-1.563-1.09 1.8-5.828-4.698-3.59.607-1.794h5.756l1.789-5.788h1.91l1.79 5.788Z"/></svg></span></button></span></div>
		<div class="tcard__head">
			<span class="avatar " style="background:var(--color-progressive)" aria-hidden="true">A</span>
			<div class="tcard__heading">
				<button class="tcard__title" type="button" data-tool="alpha" aria-label="Quick look: Alpha" style="appearance: none; border: 0; background: none; padding: 0; color: inherit; font-family: inherit; text-align: start; cursor: pointer;" dir="auto">Alpha</button>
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
	<article class="tcard tcard--health-unknown" data-tool="bravo">
		<div class="tcard__topline"><span class="tcard__meta" dir="auto">Any wiki</span><span class="tcard__topmeta"><u|2026-01-01T00:00:00Z|tcard__when><button class="favbtn favbtn--sm favbtn--bare" type="button" data-fav="bravo" aria-pressed="false" aria-label="Save to favorites"><span class="favbtn__ic" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M12.744 6.793H18.5l.607 1.795-4.7 3.589 1.802 5.828-1.563 1.09L10 15.545l-4.646 3.55-1.563-1.09 1.8-5.828-4.698-3.59.607-1.794h5.756l1.789-5.788h1.91l1.79 5.788Z"/></svg></span></button></span></div>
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
	</div>`,
	detail_demo_emptytools: `
	<div class="container page">
		<a class="back" href="/lists">← All lists</a>
		<div class="section-head"><h1 class="page__title" dir="auto">Empty Demo <span class="sync-badge sync-badge--local-draft">Saved locally</span> <span class="lcard__count">0 tools</span></h1></div>
		<div class="prose page__intro"></div>
		<p class="empty">This list has no tools yet.</p>
	</div>`,
	detail_demo_out: `
	<div class="container page">
		<a class="back" href="/lists">← All lists</a>
		<div class="section-head"><h1 class="page__title" dir="auto">Demo List <span class="sync-badge sync-badge--local-draft">Saved locally</span> <span class="lcard__count">1 tool</span></h1></div>
		<div class="prose page__intro" dir="auto">demo desc</div>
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
	</div>`,
	detail_live: `
	<div class="container page">
		<a class="back" href="/lists">← All lists</a>
		<div class="section-head"><h1 class="page__title" dir="auto">Curated One <span class="lcard__count">2 tools</span></h1></div>
		<div class="prose page__intro" dir="auto">First list</div>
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
	</div>`,
	edit_create: `
	<div class="container page le">
		<a class="back" href="/my-lists">← Back</a>
		<h1 class="page__title">Create a list <span class="exp-badge">Experimental</span></h1>
		<form data-le-form>
			
			<label class="le__label">Title
		
		<input class="le__input" id="le-title" type="text" required aria-describedby="le-title-err" maxlength="120" value=""  /><span class="le__error" id="le-title-err" hidden></span></label>
			<label class="le__label">Description
		<textarea class="le__input" id="le-desc" rows="3" maxlength="600"></textarea></label>
			<h2 class="le__h2">Tools <span class="le__count" data-le-count></span></h2>
			
			<ol class="le__tools" data-le-tools></ol>
			<div class="le__add">
				<input class="le__input" id="le-q" type="search" aria-label="Search tools to add" placeholder="Search tools to add…" autocomplete="off" />
				<button class="btn btn--outline btn--md" type="button" data-le-search>Search</button>
			</div>
			<div class="le__results" data-le-results></div>
			<div class="le__actions">
				<button class="btn btn--primary btn--md" type="submit">Create list</button>
				
			</div>
			<p class="at__result" data-official-result aria-live="polite"></p>
		</form>
	</div>`,
	edit_edit: `
	<div class="container page le">
		<a class="back" href="/lists/demo-1">← Back</a>
		<h1 class="page__title">Edit list <span class="exp-badge">Experimental</span></h1>
		<form data-le-form>
			<div class="sync-panel sync-panel--local-draft">
		<div class="sync-panel__head"><strong>List write status</strong> <span class="sync-badge sync-badge--local-draft">Saved locally</span></div>
		
		<div class="sync-panel__actions"><button class="btn btn--danger btn--sm" type="button" data-le-delete><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="m16 8-1.087 12H5.087L4 8h2l.913 10h6.174L14 8zM13 4h5v2H2V4h5V0h6zM9 4h2V2H9z"/></svg> Discard local list</button></div>
	</div>
			<div class="sync-field-wrap"><label class="le__label">Title
		
		<input class="le__input" id="le-title" type="text" required aria-describedby="le-title-err" maxlength="120" value="Edit Me"  /><span class="le__error" id="le-title-err" hidden></span></label><span class="sync-field" aria-label="Title provenance"><span class="sync-field__name">Title</span><span class="sync-badge sync-badge--local-draft">Saved locally</span></span></div>
			<div class="sync-field-wrap"><label class="le__label">Description
		<textarea class="le__input" id="le-desc" rows="3" maxlength="600">desc</textarea></label><span class="sync-field" aria-label="Description provenance"><span class="sync-field__name">Description</span><span class="sync-badge sync-badge--local-draft">Saved locally</span></span></div>
			<h2 class="le__h2">Tools <span class="le__count" data-le-count></span></h2>
			<span class="sync-field" aria-label="Tools provenance"><span class="sync-field__name">Tools</span><span class="sync-badge sync-badge--local-draft">Saved locally</span></span>
			<ol class="le__tools" data-le-tools></ol>
			<div class="le__add">
				<input class="le__input" id="le-q" type="search" aria-label="Search tools to add" placeholder="Search tools to add…" autocomplete="off" />
				<button class="btn btn--outline btn--md" type="button" data-le-search>Search</button>
			</div>
			<div class="le__results" data-le-results></div>
			<div class="le__actions">
				<button class="btn btn--primary btn--md" type="submit">Save changes</button>
				
			</div>
			<p class="at__result" data-official-result aria-live="polite"></p>
		</form>
	</div>`,
	favorites: `<div class="container page account-data account-workbench">
		<header class="account-workbench__hero">
			<div class="account-workbench__identity">
				<span class="avatar avatar--lg account-workbench__avatar" style="background:var(--color-progressive)" aria-hidden="true">T</span>
				<div class="account-workbench__copy">
					<p class="account-workbench__eyebrow">Signed in as <span dir="auto">Toolhub account</span></p>
					<h1 class="page__title">Favorites</h1>
					<p class="page__intro">Tools you saved for quick return, comparison, or later curation.</p>
				</div>
			</div>
		</header>
		<nav class="tab-bar account-workbench__nav" aria-label="Account pages">
		<a class="tab-bar__item account-workbench__nav-item" href="/my-lists">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M3 16H1v-2h2zm16 0H5v-2h14zM3 11H1V9h2zm16 0H5V9h14zM3 6H1V4h2zm16 0H5V4h14z"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">Your lists</span>
				</span>
			</a><a class="tab-bar__item account-workbench__nav-item" href="/my-tools">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M10 8.5a1.5 1.5 0 110 3 1.5 1.5 0 010-3"/><path d="M11.74 3.218a7 7 0 011.822.757l2.095-1.046 1.414 1.414-1.047 2.094c.334.562.591 1.174.757 1.823L19 9v2l-2.219.74a7 7 0 01-.757 1.822l1.047 2.095-1.414 1.414-2.095-1.047a7 7 0 01-1.823.757L11 19H9l-.74-2.219a7 7 0 01-1.823-.757l-2.094 1.047-1.414-1.414 1.046-2.095a7 7 0 01-.757-1.823L1 11V9l2.218-.74a7 7 0 01.757-1.823L2.929 4.343l1.414-1.414 2.094 1.046a7 7 0 011.823-.757L9 1h2zM10 5a5 5 0 100 10 5 5 0 000-10"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">My tools</span>
				</span>
			</a><a class="tab-bar__item account-workbench__nav-item is-active" href="/favorites" aria-current="page">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M12.744 6.793H18.5l.607 1.795-4.7 3.589 1.802 5.828-1.563 1.09L10 15.545l-4.646 3.55-1.563-1.09 1.8-5.828-4.698-3.59.607-1.794h5.756l1.789-5.788h1.91l1.79 5.788Zm-4.013 2H4.456l3.459 2.643-1.289 4.17L10 13.027l3.373 2.577-1.288-4.17 3.459-2.642h-4.275L10 4.687z"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">Favorites</span>
				</span>
			</a><a class="tab-bar__item account-workbench__nav-item" href="/developer-settings">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M13.75 6a1.5 1.5 0 110 3 1.5 1.5 0 010-3"/><path d="M13.706 1.5C17.128 1.5 20 4.133 20 7.5s-2.872 6-6.294 6c-.65 0-1.28-.095-1.873-.27q-.007-.004-.016-.006L9.855 15H9v2H7v1.5H1l-1-1v-2.435L7.446 8.13a6 6 0 01-.034-.631c0-3.367 2.872-6 6.294-6Zm0 2c-2.426 0-4.294 1.844-4.294 4q0 .407.083.79l.12.555L2 15.935v.565h3V15h2v-2h2.086l2.3-2.081.584.24a4.5 4.5 0 001.736.341c2.426 0 4.294-1.844 4.294-4s-1.868-4-4.294-4"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">Developer settings</span>
				</span>
			</a><a class="tab-bar__item account-workbench__nav-item" href="/preferences">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M18 2a1 1 0 011 1v10a1 1 0 01-1 1h-5v2h2a1 1 0 010 2H6a1 1 0 010-2h2v-2H2a1 1 0 01-1-1V3a1 1 0 011-1zm-1 2H3v8h14z"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">Preferences</span>
				</span>
			</a>
	</nav>
		<div class="account-workbench__body"><ul class="card-grid grid-tools" role="list"><li>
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
	</article></li></ul></div>
	</div>`,
	favorites_empty: `<div class="container page account-data account-workbench">
		<header class="account-workbench__hero">
			<div class="account-workbench__identity">
				<span class="avatar avatar--lg account-workbench__avatar" style="background:var(--color-progressive)" aria-hidden="true">T</span>
				<div class="account-workbench__copy">
					<p class="account-workbench__eyebrow">Signed in as <span dir="auto">Toolhub account</span></p>
					<h1 class="page__title">Favorites</h1>
					<p class="page__intro">Tools you saved for quick return, comparison, or later curation.</p>
				</div>
			</div>
		</header>
		<nav class="tab-bar account-workbench__nav" aria-label="Account pages">
		<a class="tab-bar__item account-workbench__nav-item" href="/my-lists">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M3 16H1v-2h2zm16 0H5v-2h14zM3 11H1V9h2zm16 0H5V9h14zM3 6H1V4h2zm16 0H5V4h14z"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">Your lists</span>
				</span>
			</a><a class="tab-bar__item account-workbench__nav-item" href="/my-tools">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M10 8.5a1.5 1.5 0 110 3 1.5 1.5 0 010-3"/><path d="M11.74 3.218a7 7 0 011.822.757l2.095-1.046 1.414 1.414-1.047 2.094c.334.562.591 1.174.757 1.823L19 9v2l-2.219.74a7 7 0 01-.757 1.822l1.047 2.095-1.414 1.414-2.095-1.047a7 7 0 01-1.823.757L11 19H9l-.74-2.219a7 7 0 01-1.823-.757l-2.094 1.047-1.414-1.414 1.046-2.095a7 7 0 01-.757-1.823L1 11V9l2.218-.74a7 7 0 01.757-1.823L2.929 4.343l1.414-1.414 2.094 1.046a7 7 0 011.823-.757L9 1h2zM10 5a5 5 0 100 10 5 5 0 000-10"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">My tools</span>
				</span>
			</a><a class="tab-bar__item account-workbench__nav-item is-active" href="/favorites" aria-current="page">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M12.744 6.793H18.5l.607 1.795-4.7 3.589 1.802 5.828-1.563 1.09L10 15.545l-4.646 3.55-1.563-1.09 1.8-5.828-4.698-3.59.607-1.794h5.756l1.789-5.788h1.91l1.79 5.788Zm-4.013 2H4.456l3.459 2.643-1.289 4.17L10 13.027l3.373 2.577-1.288-4.17 3.459-2.642h-4.275L10 4.687z"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">Favorites</span>
				</span>
			</a><a class="tab-bar__item account-workbench__nav-item" href="/developer-settings">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M13.75 6a1.5 1.5 0 110 3 1.5 1.5 0 010-3"/><path d="M13.706 1.5C17.128 1.5 20 4.133 20 7.5s-2.872 6-6.294 6c-.65 0-1.28-.095-1.873-.27q-.007-.004-.016-.006L9.855 15H9v2H7v1.5H1l-1-1v-2.435L7.446 8.13a6 6 0 01-.034-.631c0-3.367 2.872-6 6.294-6Zm0 2c-2.426 0-4.294 1.844-4.294 4q0 .407.083.79l.12.555L2 15.935v.565h3V15h2v-2h2.086l2.3-2.081.584.24a4.5 4.5 0 001.736.341c2.426 0 4.294-1.844 4.294-4s-1.868-4-4.294-4"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">Developer settings</span>
				</span>
			</a><a class="tab-bar__item account-workbench__nav-item" href="/preferences">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M18 2a1 1 0 011 1v10a1 1 0 01-1 1h-5v2h2a1 1 0 010 2H6a1 1 0 010-2h2v-2H2a1 1 0 01-1-1V3a1 1 0 011-1zm-1 2H3v8h14z"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">Preferences</span>
				</span>
			</a>
	</nav>
		<div class="account-workbench__body"><div class="account-empty">
		<span class="account-empty__icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M12.744 6.793H18.5l.607 1.795-4.7 3.589 1.802 5.828-1.563 1.09L10 15.545l-4.646 3.55-1.563-1.09 1.8-5.828-4.698-3.59.607-1.794h5.756l1.789-5.788h1.91l1.79 5.788Z"/></svg></span>
		<div class="account-empty__copy">
			<h2>No favorites yet</h2>
			<p>Save tools from any card or tool page and they will appear here.</p>
			<div class="account-empty__actions"><a class="btn btn--primary btn--md" href="/search"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M8 1a7 7 0 015.605 11.191l5.102 5.102-1.414 1.414-5.102-5.102A7 7 0 118 1m0 2a5 5 0 100 10A5 5 0 008 3"/></svg> Browse tools</a></div>
		</div>
	</div></div>
	</div>`,
	le_results: `<button class="le__result is-in" type="button" data-add="a" disabled="">
						<svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M18.154 3.837 8.034 16.62l-1.384.18-4.8-3.6 1.2-1.6 4.02 3.015 9.517-12.02z"></path></svg> <span dir="auto">A</span></button><button class="le__result" type="button" data-add="c">
						<svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M11.005 9H16v2h-4.995v5.005h-2V11H4V9h5.005V4.005h2z"></path></svg> <span dir="auto">C</span></button>`,
	le_rows: `
				<li data-tn="a"><span class="le__tn" dir="auto">a</span>
					<span class="le__rowact">
						<button class="btn btn--icon btn--sm" aria-label="Move up" type="button" disabled="" data-move="up"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="m10 7 7.5 7.5-1.41 1.41L10 9.83l-6.09 6.08L2.5 14.5z"></path></svg></button>
						<button class="btn btn--icon btn--sm" aria-label="Move down" type="button" data-move="down"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M10 13 2.5 5.5 3.91 4.09 10 10.17l6.09-6.08L17.5 5.5z"></path></svg></button>
						<button class="btn btn--icon btn--danger btn--sm" aria-label="Remove from list" type="button" data-rm=""><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M16.707 4.707 11.414 10l5.293 5.293-1.414 1.414L10 11.414l-5.293 5.293-1.414-1.414L8.586 10 3.293 4.707l1.414-1.414L10 8.586l5.293-5.293z"></path></svg></button>
					</span></li>
				<li data-tn="b"><span class="le__tn" dir="auto">b</span>
					<span class="le__rowact">
						<button class="btn btn--icon btn--sm" aria-label="Move up" type="button" data-move="up"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="m10 7 7.5 7.5-1.41 1.41L10 9.83l-6.09 6.08L2.5 14.5z"></path></svg></button>
						<button class="btn btn--icon btn--sm" aria-label="Move down" type="button" data-move="down"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M10 13 2.5 5.5 3.91 4.09 10 10.17l6.09-6.08L17.5 5.5z"></path></svg></button>
						<button class="btn btn--icon btn--danger btn--sm" aria-label="Remove from list" type="button" data-rm=""><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M16.707 4.707 11.414 10l5.293 5.293-1.414 1.414L10 11.414l-5.293 5.293-1.414-1.414L8.586 10 3.293 4.707l1.414-1.414L10 8.586l5.293-5.293z"></path></svg></button>
					</span></li>
				<li data-tn="c"><span class="le__tn" dir="auto">c</span>
					<span class="le__rowact">
						<button class="btn btn--icon btn--sm" aria-label="Move up" type="button" data-move="up"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="m10 7 7.5 7.5-1.41 1.41L10 9.83l-6.09 6.08L2.5 14.5z"></path></svg></button>
						<button class="btn btn--icon btn--sm" aria-label="Move down" type="button" disabled="" data-move="down"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M10 13 2.5 5.5 3.91 4.09 10 10.17l6.09-6.08L17.5 5.5z"></path></svg></button>
						<button class="btn btn--icon btn--danger btn--sm" aria-label="Remove from list" type="button" data-rm=""><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M16.707 4.707 11.414 10l5.293 5.293-1.414 1.414L10 11.414l-5.293 5.293-1.414-1.414L8.586 10 3.293 4.707l1.414-1.414L10 8.586l5.293-5.293z"></path></svg></button>
					</span></li>`,
	mylists: `<div class="container page account-data account-workbench">
		<header class="account-workbench__hero">
			<div class="account-workbench__identity">
				<span class="avatar avatar--lg account-workbench__avatar" style="background:var(--color-progressive)" aria-hidden="true">T</span>
				<div class="account-workbench__copy">
					<p class="account-workbench__eyebrow">Signed in as <span dir="auto">Toolhub account</span></p>
					<h1 class="page__title">Your lists</h1>
					<p class="page__intro">Lists you create or edit in Evolved, including drafts and local fallbacks.</p>
				</div>
			</div>
		</header>
		<nav class="tab-bar account-workbench__nav" aria-label="Account pages">
		<a class="tab-bar__item account-workbench__nav-item is-active" href="/my-lists" aria-current="page">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M3 16H1v-2h2zm16 0H5v-2h14zM3 11H1V9h2zm16 0H5V9h14zM3 6H1V4h2zm16 0H5V4h14z"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">Your lists</span>
				</span>
			</a><a class="tab-bar__item account-workbench__nav-item" href="/my-tools">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M10 8.5a1.5 1.5 0 110 3 1.5 1.5 0 010-3"/><path d="M11.74 3.218a7 7 0 011.822.757l2.095-1.046 1.414 1.414-1.047 2.094c.334.562.591 1.174.757 1.823L19 9v2l-2.219.74a7 7 0 01-.757 1.822l1.047 2.095-1.414 1.414-2.095-1.047a7 7 0 01-1.823.757L11 19H9l-.74-2.219a7 7 0 01-1.823-.757l-2.094 1.047-1.414-1.414 1.046-2.095a7 7 0 01-.757-1.823L1 11V9l2.218-.74a7 7 0 01.757-1.823L2.929 4.343l1.414-1.414 2.094 1.046a7 7 0 011.823-.757L9 1h2zM10 5a5 5 0 100 10 5 5 0 000-10"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">My tools</span>
				</span>
			</a><a class="tab-bar__item account-workbench__nav-item" href="/favorites">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M12.744 6.793H18.5l.607 1.795-4.7 3.589 1.802 5.828-1.563 1.09L10 15.545l-4.646 3.55-1.563-1.09 1.8-5.828-4.698-3.59.607-1.794h5.756l1.789-5.788h1.91l1.79 5.788Zm-4.013 2H4.456l3.459 2.643-1.289 4.17L10 13.027l3.373 2.577-1.288-4.17 3.459-2.642h-4.275L10 4.687z"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">Favorites</span>
				</span>
			</a><a class="tab-bar__item account-workbench__nav-item" href="/developer-settings">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M13.75 6a1.5 1.5 0 110 3 1.5 1.5 0 010-3"/><path d="M13.706 1.5C17.128 1.5 20 4.133 20 7.5s-2.872 6-6.294 6c-.65 0-1.28-.095-1.873-.27q-.007-.004-.016-.006L9.855 15H9v2H7v1.5H1l-1-1v-2.435L7.446 8.13a6 6 0 01-.034-.631c0-3.367 2.872-6 6.294-6Zm0 2c-2.426 0-4.294 1.844-4.294 4q0 .407.083.79l.12.555L2 15.935v.565h3V15h2v-2h2.086l2.3-2.081.584.24a4.5 4.5 0 001.736.341c2.426 0 4.294-1.844 4.294-4s-1.868-4-4.294-4"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">Developer settings</span>
				</span>
			</a><a class="tab-bar__item account-workbench__nav-item" href="/preferences">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M18 2a1 1 0 011 1v10a1 1 0 01-1 1h-5v2h2a1 1 0 010 2H6a1 1 0 010-2h2v-2H2a1 1 0 01-1-1V3a1 1 0 011-1zm-1 2H3v8h14z"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">Preferences</span>
				</span>
			</a>
	</nav>
		<div class="account-workbench__toolbar"><div class="account-workbench__actions"><a class="btn btn--primary btn--md" href="/lists/create"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M11.005 9H16v2h-4.995v5.005h-2V11H4V9h5.005V4.005h2z"/></svg> Create a list</a></div></div>
		<div class="account-workbench__body"><ul class="card-grid grid-lists" role="list"><li>
	<a class="lcard" href="/lists/demo-1" aria-label="Mine list, 2 tools">
		<span class="avatar " style="background:var(--wmf-red-aaa)" aria-hidden="true">M</span>
		<div class="lcard__body">
			<div class="lcard__title" dir="auto">Mine <span class="lcard__count">2 tools</span> <span class="sync-badge sync-badge--local-draft">Saved locally</span></div>
			<div class="lcard__desc" dir="auto">d</div>
		</div>
	</a></li></ul></div>
	</div>`,
	mylists_empty: `<div class="container page account-data account-workbench">
		<header class="account-workbench__hero">
			<div class="account-workbench__identity">
				<span class="avatar avatar--lg account-workbench__avatar" style="background:var(--color-progressive)" aria-hidden="true">T</span>
				<div class="account-workbench__copy">
					<p class="account-workbench__eyebrow">Signed in as <span dir="auto">Toolhub account</span></p>
					<h1 class="page__title">Your lists</h1>
					<p class="page__intro">Lists you create or edit in Evolved, including drafts and local fallbacks.</p>
				</div>
			</div>
		</header>
		<nav class="tab-bar account-workbench__nav" aria-label="Account pages">
		<a class="tab-bar__item account-workbench__nav-item is-active" href="/my-lists" aria-current="page">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M3 16H1v-2h2zm16 0H5v-2h14zM3 11H1V9h2zm16 0H5V9h14zM3 6H1V4h2zm16 0H5V4h14z"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">Your lists</span>
				</span>
			</a><a class="tab-bar__item account-workbench__nav-item" href="/my-tools">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M10 8.5a1.5 1.5 0 110 3 1.5 1.5 0 010-3"/><path d="M11.74 3.218a7 7 0 011.822.757l2.095-1.046 1.414 1.414-1.047 2.094c.334.562.591 1.174.757 1.823L19 9v2l-2.219.74a7 7 0 01-.757 1.822l1.047 2.095-1.414 1.414-2.095-1.047a7 7 0 01-1.823.757L11 19H9l-.74-2.219a7 7 0 01-1.823-.757l-2.094 1.047-1.414-1.414 1.046-2.095a7 7 0 01-.757-1.823L1 11V9l2.218-.74a7 7 0 01.757-1.823L2.929 4.343l1.414-1.414 2.094 1.046a7 7 0 011.823-.757L9 1h2zM10 5a5 5 0 100 10 5 5 0 000-10"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">My tools</span>
				</span>
			</a><a class="tab-bar__item account-workbench__nav-item" href="/favorites">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M12.744 6.793H18.5l.607 1.795-4.7 3.589 1.802 5.828-1.563 1.09L10 15.545l-4.646 3.55-1.563-1.09 1.8-5.828-4.698-3.59.607-1.794h5.756l1.789-5.788h1.91l1.79 5.788Zm-4.013 2H4.456l3.459 2.643-1.289 4.17L10 13.027l3.373 2.577-1.288-4.17 3.459-2.642h-4.275L10 4.687z"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">Favorites</span>
				</span>
			</a><a class="tab-bar__item account-workbench__nav-item" href="/developer-settings">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M13.75 6a1.5 1.5 0 110 3 1.5 1.5 0 010-3"/><path d="M13.706 1.5C17.128 1.5 20 4.133 20 7.5s-2.872 6-6.294 6c-.65 0-1.28-.095-1.873-.27q-.007-.004-.016-.006L9.855 15H9v2H7v1.5H1l-1-1v-2.435L7.446 8.13a6 6 0 01-.034-.631c0-3.367 2.872-6 6.294-6Zm0 2c-2.426 0-4.294 1.844-4.294 4q0 .407.083.79l.12.555L2 15.935v.565h3V15h2v-2h2.086l2.3-2.081.584.24a4.5 4.5 0 001.736.341c2.426 0 4.294-1.844 4.294-4s-1.868-4-4.294-4"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">Developer settings</span>
				</span>
			</a><a class="tab-bar__item account-workbench__nav-item" href="/preferences">
				<span class="tab-bar__icon account-workbench__nav-icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M18 2a1 1 0 011 1v10a1 1 0 01-1 1h-5v2h2a1 1 0 010 2H6a1 1 0 010-2h2v-2H2a1 1 0 01-1-1V3a1 1 0 011-1zm-1 2H3v8h14z"/></svg></span>
				<span class="tab-bar__copy account-workbench__nav-copy">
					<span class="tab-bar__label account-workbench__nav-label">Preferences</span>
				</span>
			</a>
	</nav>
		<div class="account-workbench__toolbar"><div class="account-workbench__actions"><a class="btn btn--primary btn--md" href="/lists/create"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M11.005 9H16v2h-4.995v5.005h-2V11H4V9h5.005V4.005h2z"/></svg> Create a list</a></div></div>
		<div class="account-workbench__body"><div class="account-empty">
		<span class="account-empty__icon" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M3 16H1v-2h2zm16 0H5v-2h14zM3 11H1V9h2zm16 0H5V9h14zM3 6H1V4h2zm16 0H5V4h14z"/></svg></span>
		<div class="account-empty__copy">
			<h2>No lists yet</h2>
			<p>Create a list to group useful tools for a task, team, or wiki workflow.</p>
			<div class="account-empty__actions"><a class="btn btn--primary btn--md" href="/lists/create"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M11.005 9H16v2h-4.995v5.005h-2V11H4V9h5.005V4.005h2z"/></svg> Create your first list</a></div>
		</div>
	</div></div>
	</div>`,
	overview_empty: `
	<div class="container page">
		<div class="section-head"><h1 class="page__title">Curated lists</h1>
			</div>
		<p class="page__intro">Community-published collections of tools for specific tasks and communities.</p>
		<p class="empty">No lists found.</p>
	</div>`,
	overview_in: `
	<div class="container page">
		<div class="section-head"><h1 class="page__title">Curated lists</h1>
			<a class="btn btn--primary btn--md" href="/lists/create"><svg class="icon" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false"><path d="M11.005 9H16v2h-4.995v5.005h-2V11H4V9h5.005V4.005h2z"/></svg> Create a list</a></div>
		<p class="page__intro">Community-published collections of tools for specific tasks and communities.</p>
		<ul class="card-grid grid-lists" role="list"><li>
	<a class="lcard" href="/lists/demo-1" aria-label="My Demo list, 1 tool">
		<span class="avatar " style="background:var(--wmf-red-aaa)" aria-hidden="true">M</span>
		<div class="lcard__body">
			<div class="lcard__title" dir="auto">My Demo <span class="lcard__count">1 tool</span> <span class="sync-badge sync-badge--local-draft">Saved locally</span></div>
			<div class="lcard__desc" dir="auto">mine</div>
		</div>
	</a></li><li>
	<a class="lcard" href="/lists/L1" aria-label="Curated One list, 2 tools">
		<span class="avatar " style="background:var(--wmf-purple)" aria-hidden="true">C</span>
		<div class="lcard__body">
			<div class="lcard__title" dir="auto">Curated One <span class="lcard__count">2 tools</span></div>
			<div class="lcard__desc" dir="auto">First list</div>
		</div>
	</a></li></ul>
	</div>`,
	overview_out: `
	<div class="container page">
		<div class="section-head"><h1 class="page__title">Curated lists</h1>
			</div>
		<p class="page__intro">Community-published collections of tools for specific tasks and communities.</p>
		<ul class="card-grid grid-lists" role="list"><li>
	<a class="lcard" href="/lists/L1" aria-label="Curated One list, 2 tools">
		<span class="avatar " style="background:var(--wmf-purple)" aria-hidden="true">C</span>
		<div class="lcard__body">
			<div class="lcard__title" dir="auto">Curated One <span class="lcard__count">2 tools</span></div>
			<div class="lcard__desc" dir="auto">First list</div>
		</div>
	</a></li></ul>
	</div>`
};

function expect(name, actual) {
	const comparable = legacyToolCardSnapshot(actual);
	if (BAKE) {
		fs.writeFileSync(`${SCRATCH}/lists__${name}.txt`, comparable);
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
		...o
	};
}
// Already-normalized Tool (for getToolsByName results).
function tool(name, o = {}) {
	return {
		name,
		title: o.title ?? name,
		description: o.description ?? "",
		keywords: o.keywords ?? [],
		maintainer: o.maintainer ?? "Unknown",
		forWikis: o.forWikis ?? [],
		toolType: o.toolType ?? null,
		deprecated: o.deprecated ?? false,
		experimental: o.experimental ?? false,
		modified: o.modified ?? "2026-01-01T00:00:00Z",
		weeklyViews: 0,
		...o
	};
}

beforeEach(() => {
	localStorage.clear();
	applyExp(false);
	setServerUser(null);
	document.body.innerHTML = "";
	for (const fn of Object.values(h)) fn.mockReset();
	h.backendGetJson.mockResolvedValue({ results: {} });
	h.paginate.mockResolvedValue([]);
	h.demoLists.mockReturnValue([]);
	h.favNames.mockReturnValue([]);
	h.isDemoListId.mockReturnValue(false);
	h.officialWrite.mockResolvedValue({ ok: true });
	h.officialWriteAvailable.mockReturnValue(false);
});

const RAW_LIST = {
	id: "L1",
	title: "Curated One",
	description: "First list",
	featured: true,
	tools: [rawTool("alpha", { title: "Alpha" }), rawTool("bravo", { title: "Bravo" })]
};

/* ---------------- viewLists ---------------- */

test("viewLists signed out: live lists only", async () => {
	h.apiGet.mockResolvedValue({ results: [RAW_LIST] });
	const r = await lists.viewLists();
	assert.equal(r.title, "Curated lists — Toolhub");
	expect("overview_out", r.html);
});

test("viewLists signed in: create button + demo lists first", async () => {
	applyExp(true);
	setServerUser("Grace Hopper");
	h.apiGet.mockResolvedValue({ results: [RAW_LIST] });
	h.demoLists.mockReturnValue([{ id: "demo-1", title: "My Demo", description: "mine", tools: [{ name: "x" }] }]);
	const r = await lists.viewLists();
	expect("overview_in", r.html);
});

test("viewLists empty", async () => {
	h.apiGet.mockResolvedValue({ results: [] });
	const r = await lists.viewLists();
	expect("overview_empty", r.html);
});

test("viewLists apiGet rejects → catch fallback empty", async () => {
	h.apiGet.mockRejectedValue(new Error("down"));
	const r = await lists.viewLists();
	assert.equal(r.html, S.overview_empty);
});

/* ---------------- viewList ---------------- */

test("viewList demo, signed in: tag + edit button + tools", async () => {
	applyExp(true);
	setServerUser("Grace Hopper");
	h.isDemoListId.mockReturnValue(true);
	h.demoListGet.mockReturnValue({
		id: "demo-1",
		title: "Demo List",
		description: "demo desc",
		tools: ["alpha", "bravo"]
	});
	h.getToolsByName.mockResolvedValue([tool("alpha", { title: "Alpha" }), tool("bravo", { title: "Bravo" })]);
	const r = await lists.viewList("demo-1");
	assert.equal(r.title, "Demo List — Toolhub");
	expect("detail_demo", r.html);
});

test("viewList demo, signed out: no edit button", async () => {
	h.isDemoListId.mockReturnValue(true);
	h.demoListGet.mockReturnValue({ id: "demo-1", title: "Demo List", description: "demo desc", tools: ["alpha"] });
	h.getToolsByName.mockResolvedValue([tool("alpha", { title: "Alpha" })]);
	const r = await lists.viewList("demo-1");
	expect("detail_demo_out", r.html);
});

test("viewList demo not found → viewNotFound", async () => {
	h.isDemoListId.mockReturnValue(true);
	h.demoListGet.mockReturnValue(null);
	const r = await lists.viewList("nope");
	assert.deepEqual(r, viewNotFound());
});

test("viewList demo empty tools", async () => {
	h.isDemoListId.mockReturnValue(true);
	h.demoListGet.mockReturnValue({ id: "demo-1", title: "Empty Demo", description: "", tools: [] });
	h.getToolsByName.mockResolvedValue([]);
	const r = await lists.viewList("demo-1");
	expect("detail_demo_emptytools", r.html);
});

test("viewList live (normalizeList)", async () => {
	h.isDemoListId.mockReturnValue(false);
	h.apiGet.mockResolvedValue(RAW_LIST);
	const r = await lists.viewList("L1");
	expect("detail_live", r.html);
});

test("viewList live 404 → viewNotFound", async () => {
	h.isDemoListId.mockReturnValue(false);
	h.apiGet.mockRejectedValue(new ApiError(404, "/api/lists/L1/"));
	const r = await lists.viewList("L1");
	assert.deepEqual(r, viewNotFound());
});

test("viewList live outage (non-404) propagates instead of faking not-found", async () => {
	h.isDemoListId.mockReturnValue(false);
	h.apiGet.mockRejectedValue(new ApiError(503, "/api/lists/L1/"));
	await assert.rejects(() => lists.viewList("L1"), /API 503 /);
});

/* ---------------- viewMyLists ---------------- */

test("viewMyLists populated", async () => {
	h.demoLists.mockReturnValue([
		{ id: "demo-1", title: "Mine", description: "d", tools: [{ name: "a" }, { name: "b" }] }
	]);
	const r = await lists.viewMyLists();
	assert.equal(r.title, "Your lists — Toolhub");
	expect("mylists", r.html);
});

test("viewMyLists empty", async () => {
	h.demoLists.mockReturnValue([]);
	const r = await lists.viewMyLists();
	expect("mylists_empty", r.html);
});

/* ---------------- viewFavorites ---------------- */

test("viewFavorites populated", async () => {
	h.favNames.mockReturnValue(["alpha"]);
	h.getToolsByName.mockResolvedValue([tool("alpha", { title: "Alpha" })]);
	const r = await lists.viewFavorites();
	assert.equal(r.title, "Favorites — Toolhub");
	expect("favorites", r.html);
});

test("viewFavorites empty", async () => {
	h.favNames.mockReturnValue([]);
	h.getToolsByName.mockResolvedValue([]);
	const r = await lists.viewFavorites();
	expect("favorites_empty", r.html);
});

/* ---------------- viewListEdit (render) ---------------- */

test("viewListEdit create", async () => {
	h.demoListNew.mockReturnValue({ id: "new-1", title: "", description: "", tools: [] });
	const r = lists.viewListEdit(null);
	assert.equal(r.title, "Create a list — Toolhub");
	expect("edit_create", r.html);
});

test("viewListEdit editing", async () => {
	h.demoListGet.mockReturnValue({ id: "demo-1", title: "Edit Me", description: "desc", tools: ["alpha", "bravo"] });
	const r = lists.viewListEdit("demo-1");
	assert.equal(r.title, "Edit list — Toolhub");
	expect("edit_edit", r.html);
});

test("viewListEdit missing source → viewNotFound", async () => {
	h.demoListGet.mockReturnValue(null);
	const r = await lists.viewListEdit("gone");
	assert.deepEqual(r, viewNotFound());
});

test("viewListEdit live 404 → viewNotFound", async () => {
	h.demoListGet.mockReturnValue(null);
	h.apiGet.mockRejectedValue(new ApiError(404, "/api/lists/gone/"));
	const r = await lists.viewListEdit("gone");
	assert.deepEqual(r, viewNotFound());
});

test("viewListEdit malformed live response → viewNotFound", async () => {
	h.demoListGet.mockReturnValue(null);
	h.apiGet.mockResolvedValue(null);
	const r = await lists.viewListEdit("gone");
	assert.deepEqual(r, viewNotFound());
});

test("viewListEdit live non-404 errors bubble to the app error boundary", async () => {
	h.demoListGet.mockReturnValue(null);
	h.apiGet.mockRejectedValue(new ApiError(503, "/api/lists/down/"));
	await assert.rejects(lists.viewListEdit("down"), /API 503/);
});

test("viewListEdit live empty response is not found", async () => {
	h.demoListGet.mockReturnValue(null);
	h.apiGet.mockResolvedValue(null);
	const r = await lists.viewListEdit("missing");
	assert.deepEqual(r, viewNotFound());
});

test("viewListEdit official source falls back to route id and object tool names", async () => {
	h.demoListGet.mockReturnValue(null);
	h.apiGet.mockResolvedValue({ tools: [{ name: "alpha" }, { title: "skip" }, "bravo"] });
	const r = await lists.viewListEdit("fallback-id");
	assert.equal(r.title, "Edit list — Toolhub");
	assert.ok(r.html.includes('href="/lists/fallback-id"'));
	document.body.innerHTML = r.html;
	r.mount();
	assert.equal(document.querySelector("[data-le-count]").textContent, "2 tools");
});

test("viewListEdit official source without tools renders an empty edit list", async () => {
	h.demoListGet.mockReturnValue(null);
	h.apiGet.mockResolvedValue({ id: 5 });
	const r = await lists.viewListEdit("5");
	document.body.innerHTML = r.html;
	r.mount();
	assert.equal(document.querySelector("[data-le-count]").textContent, "0 tools");
});

test("viewListEdit create without a local draft source → viewNotFound", async () => {
	h.demoListNew.mockReturnValue(null);
	const r = lists.viewListEdit(null);
	assert.deepEqual(r, viewNotFound());
});

/* ---------------- viewListEdit mount ---------------- */

function mountEdit(id, src) {
	if (id === null) h.demoListNew.mockReturnValue(src);
	else h.demoListGet.mockReturnValue(src);
	const r = lists.viewListEdit(id);
	document.body.innerHTML = r.html;
	r.mount();
	return r;
}

const tick = () => new Promise((res) => setTimeout(res, 0));

function confirmChangeReview() {
	const confirm = document.querySelector("[data-change-review-confirm]");
	assert.ok(confirm, "change review confirmation is visible");
	confirm.dispatchEvent(new MouseEvent("click", { bubbles: true }));
}

test("mount edit: renders tool rows with count and move-button disabled states", () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: ["alpha", "bravo", "charlie"] });
	const count = document.querySelector("[data-le-count]");
	assert.equal(count.textContent, "3 tools");
	const rows = document.querySelectorAll("[data-le-tools] [data-tn]");
	assert.equal(rows.length, 3);
	// first row: move-up disabled; last row: move-down disabled
	assert.ok(rows[0].querySelector('[data-move="up"]').hasAttribute("disabled"));
	assert.ok(!rows[0].querySelector('[data-move="down"]').hasAttribute("disabled"));
	assert.ok(rows[2].querySelector('[data-move="down"]').hasAttribute("disabled"));
});

test("mount edit: empty tool list shows placeholder", () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: [] });
	assert.ok(document.querySelector("[data-le-tools]").innerHTML.includes("No tools yet — search below to add some."));
});

test("mount edit: missing tool array is treated as empty", () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "" });
	assert.equal(document.querySelector("[data-le-count]").textContent, "0 tools");
});

test("mount edit: clicking outside a tool row is ignored", () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: ["alpha"] });
	document.querySelector("[data-le-tools]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	assert.equal(document.querySelectorAll("[data-le-tools] [data-tn]").length, 1);
});

test("mount edit: move down then up reorders", () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: ["a", "b"] });
	const tools = document.querySelector("[data-le-tools]");
	tools.querySelector('[data-tn="a"] [data-move="down"]').dispatchEvent(new MouseEvent("click", { bubbles: true }));
	let order = [...tools.querySelectorAll("[data-tn]")].map((li) => li.getAttribute("data-tn"));
	assert.deepEqual(order, ["b", "a"]);
	tools.querySelector('[data-tn="a"] [data-move="up"]').dispatchEvent(new MouseEvent("click", { bubbles: true }));
	order = [...tools.querySelectorAll("[data-tn]")].map((li) => li.getAttribute("data-tn"));
	assert.deepEqual(order, ["a", "b"]);
});

test("mount edit: remove deletes a tool", () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: ["a", "b"] });
	const tools = document.querySelector("[data-le-tools]");
	tools.querySelector('[data-tn="a"] [data-rm]').dispatchEvent(new MouseEvent("click", { bubbles: true }));
	const order = [...tools.querySelectorAll("[data-tn]")].map((li) => li.getAttribute("data-tn"));
	assert.deepEqual(order, ["b"]);
	assert.equal(document.querySelector("[data-le-count]").textContent, "1 tool");
});

test("mount edit: clicking a no-op move at the boundary does nothing", () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: ["a", "b"] });
	const tools = document.querySelector("[data-le-tools]");
	// move up on first row (i===0) → guarded no-op
	tools.querySelector('[data-tn="a"] [data-move="up"]').dispatchEvent(new MouseEvent("click", { bubbles: true }));
	const order = [...tools.querySelectorAll("[data-tn]")].map((li) => li.getAttribute("data-tn"));
	assert.deepEqual(order, ["a", "b"]);
});

test("mount edit: search renders results and add appends a tool", async () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: ["a"] });
	h.apiGet.mockResolvedValue({ results: [rawTool("a", { title: "A" }), rawTool("c", { title: "C" })] });
	document.querySelector("#le-q").value = "x";
	document.querySelector("[data-le-search]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await tick();
	const results = document.querySelector("[data-le-results]");
	// "a" already in list → disabled result; "c" addable
	assert.ok(results.querySelector('[data-add="a"]').hasAttribute("disabled"));
	results.dispatchEvent(new MouseEvent("click", { bubbles: true }));
	results.insertAdjacentHTML("beforeend", '<button class="le__result" type="button" data-add="a"></button>');
	results.querySelectorAll('[data-add="a"]')[1].dispatchEvent(new MouseEvent("click", { bubbles: true }));
	assert.deepEqual(
		[...document.querySelectorAll("[data-le-tools] [data-tn]")].map((li) => li.getAttribute("data-tn")),
		["a"]
	);
	const addC = results.querySelector('[data-add="c"]');
	assert.ok(!addC.hasAttribute("disabled"));
	addC.dispatchEvent(new MouseEvent("click", { bubbles: true }));
	const order = [...document.querySelectorAll("[data-le-tools] [data-tn]")].map((li) => li.getAttribute("data-tn"));
	assert.deepEqual(order, ["a", "c"]);
	assert.ok(addC.hasAttribute("disabled"), "added button becomes disabled");
});

test.each(["result", "error"])("mount edit: an older search %s cannot replace newer results", async (outcome) => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: [] });
	const older = Promise.withResolvers();
	h.apiGet
		.mockReturnValueOnce(older.promise)
		.mockResolvedValueOnce({ results: [rawTool("new-tool", { title: "New tool" })] });
	const input = document.querySelector("#le-q");
	const search = document.querySelector("[data-le-search]");
	const results = document.querySelector("[data-le-results]");

	input.value = "old";
	search.click();
	input.value = "new";
	search.click();
	await tick();
	assert.ok(results.querySelector('[data-add="new-tool"]'));

	if (outcome === "error") older.reject(new Error("Old search failed"));
	else older.resolve({ results: [rawTool("old-tool", { title: "Old tool" })] });
	await tick();
	assert.ok(results.querySelector('[data-add="new-tool"]'));
});

test("mount edit: empty search query is ignored", async () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: [] });
	document.querySelector("#le-q").value = "   ";
	document.querySelector("[data-le-search]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await tick();
	assert.equal(document.querySelector("[data-le-results]").innerHTML, "");
});

test("mount edit: search with no matches (response {} → exercises `data.results || []`)", async () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: [] });
	h.apiGet.mockResolvedValue({});
	document.querySelector("#le-q").value = "zz";
	document.querySelector("[data-le-search]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await tick();
	assert.ok(document.querySelector("[data-le-results]").innerHTML.includes("No matches."));
});

test("mount edit: search failure shows error", async () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: [] });
	h.apiGet.mockRejectedValue(new Error("boom"));
	document.querySelector("#le-q").value = "zz";
	document.querySelector("[data-le-search]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await tick();
	assert.ok(document.querySelector("[data-le-results]").innerHTML.includes("Search failed."));
});

test("mount edit: Enter in search triggers search", async () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: [] });
	h.apiGet.mockResolvedValue({ results: [rawTool("c", { title: "C" })] });
	const q = document.querySelector("#le-q");
	q.value = "c";
	q.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
	await tick();
	assert.ok(document.querySelector("[data-le-results]").querySelector('[data-add="c"]'));
});

test("mount edit: non-Enter key does not search", async () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: [] });
	document.querySelector("#le-q").value = "c";
	document.querySelector("#le-q").dispatchEvent(new KeyboardEvent("keydown", { key: "a", bubbles: true }));
	await tick();
	assert.equal(h.apiGet.mock.calls.length, 0);
});

test("mount edit: submit without Toolhub sign-in is blocked", () => {
	mountEdit("demo-1", { id: "demo-1", title: "Orig", description: "", tools: ["a"] });
	document.querySelector("#le-title").value = "New Title";
	document.querySelector("#le-desc").value = "New Desc";
	document.querySelector("[data-le-form]").dispatchEvent(new Event("submit", { cancelable: true }));
	assert.equal(h.demoListSave.mock.calls.length, 0);
	assert.equal(h.navigateTo.mock.calls.length, 0);
	assert.equal(
		document.querySelector("[data-official-result]").textContent,
		"Toolhub sign-in is required before saving lists."
	);
});

test("mount create: signed-in submit publishes to official Toolhub first", async () => {
	h.officialWriteAvailable.mockReturnValue(true);
	h.officialWrite.mockResolvedValue({ ok: true, toolhub: { id: 42 } });
	mountEdit(null, { id: "new-1", title: "", description: "", tools: ["alpha"] });
	document.querySelector("#le-title").value = "Official List";
	document.querySelector("#le-desc").value = "Shared list";
	document.querySelector("[data-le-form]").dispatchEvent(new Event("submit", { cancelable: true }));
	await tick();
	assert.deepEqual(h.officialWrite.mock.calls[0], [
		"POST",
		"/v1/write/lists/",
		{
			clientId: "new-1",
			title: "Official List",
			description: "Shared list",
			published: true,
			tools: ["alpha"],
			comment: "Published from Toolhub Evolved"
		}
	]);
	assert.deepEqual(h.demoListDelete.mock.calls[0], ["new-1"]);
	assert.equal(h.demoListSave.mock.calls.length, 0);
	assert.equal(h.clearApiCache.mock.calls.length, 1);
	assert.deepEqual(h.navigateTo.mock.calls.at(-1), ["/lists/42"]);
});

test("mount create: Toolhub validation fallback stores a local list with provenance", async () => {
	h.officialWriteAvailable.mockReturnValue(true);
	h.officialWrite.mockResolvedValue(
		localFallbackResponse("permission denied", {
			id: "new-1",
			title: "Official List",
			description: "Shared list",
			tools: ["alpha"],
			validationErrors: [{ field: "title", message: "Not allowed." }]
		})
	);
	mountEdit(null, { id: "new-1", title: "", description: "", tools: ["alpha"] });
	document.querySelector("#le-title").value = "Official List";
	document.querySelector("#le-desc").value = "Shared list";
	document.querySelector("[data-le-form]").dispatchEvent(new Event("submit", { cancelable: true }));
	await tick();
	assert.deepEqual(h.demoListSave.mock.calls[0], [
		{
			id: "new-1",
			title: "Official List",
			description: "Shared list",
			tools: ["alpha"]
		},
		{
			source: "local",
			syncStatus: "local_fallback",
			lastError: "permission denied",
			toolhubResponse: { message: "permission denied" },
			validationErrors: [{ field: "title", message: "Not allowed." }]
		}
	]);
	assert.equal(h.demoListDelete.mock.calls.length, 0);
	assert.equal(h.clearApiCache.mock.calls.length, 0);
	assert.equal(h.navigateTo.mock.calls.length, 0);
	assert.ok(document.querySelector("[data-official-result]").textContent.includes("permission denied"));
});

test("mount create: sparse Toolhub fallback uses form values and an unknown-error message", async () => {
	h.officialWriteAvailable.mockReturnValue(true);
	h.officialWrite.mockResolvedValue({
		result: "local_fallback",
		syncStatus: "local_fallback",
		local: { source: "local", syncStatus: "local_fallback" }
	});
	mountEdit(null, { id: "new-1", title: "", description: "", tools: ["alpha"] });
	document.querySelector("#le-title").value = "Official List";
	document.querySelector("#le-desc").value = "Shared list";
	document.querySelector("[data-le-form]").dispatchEvent(new Event("submit", { cancelable: true }));
	await tick();
	assert.deepEqual(h.demoListSave.mock.calls[0], [
		{
			id: "new-1",
			title: "Official List",
			description: "Shared list",
			tools: ["alpha"]
		},
		{ source: "local", syncStatus: "local_fallback" }
	]);
	assert.ok(
		document.querySelector("[data-official-result]").textContent.includes("The request could not be completed")
	);
});

test("mount local edit: retry publishes the fallback list to Toolhub", async () => {
	h.officialWriteAvailable.mockReturnValue(true);
	h.officialWrite.mockResolvedValue({ result: "official", syncStatus: "official", toolhub: { id: 42 } });
	mountEdit("demo-1", {
		id: "demo-1",
		title: "Fallback",
		description: "",
		tools: ["alpha"],
		syncStatus: "local_fallback"
	});
	document.querySelector("[data-le-retry]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await tick();
	assert.deepEqual(h.officialWrite.mock.calls[0], ["POST", "/v1/write/lists/demo-1/retry/"]);
	assert.deepEqual(h.demoListDelete.mock.calls[0], ["demo-1"]);
	assert.equal(h.clearApiCache.mock.calls.length, 1);
	assert.deepEqual(h.navigateTo.mock.calls.at(-1), ["/lists/42"]);
});

test("mount local edit: retry keeps the local fallback when Toolhub still rejects it", async () => {
	h.officialWriteAvailable.mockReturnValue(true);
	h.officialWrite.mockResolvedValue(
		localFallbackResponse("still denied", { id: "demo-1", title: "Fallback", description: "d", tools: ["alpha"] })
	);
	mountEdit("demo-1", {
		id: "demo-1",
		title: "Fallback",
		description: "d",
		tools: ["alpha"],
		syncStatus: "local_fallback"
	});
	document.querySelector("[data-le-retry]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await tick();
	assert.deepEqual(h.demoListSave.mock.calls[0], [
		{ id: "demo-1", title: "Fallback", description: "d", tools: ["alpha"] },
		{
			source: "local",
			syncStatus: "local_fallback",
			lastError: "still denied",
			toolhubResponse: { message: "still denied" }
		}
	]);
	assert.equal(h.navigateTo.mock.calls.length, 0);
	assert.ok(document.querySelector("[data-official-result]").textContent.includes("still denied"));
});

test("mount local edit: retry transport failure stays on the form", async () => {
	h.officialWriteAvailable.mockReturnValue(true);
	h.officialWrite.mockRejectedValue(new Error("session expired"));
	mountEdit("demo-1", {
		id: "demo-1",
		title: "Fallback",
		description: "",
		tools: ["alpha"],
		syncStatus: "local_fallback"
	});
	document.querySelector("[data-le-retry]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await tick();
	assert.deepEqual(h.officialWrite.mock.calls[0], ["POST", "/v1/write/lists/demo-1/retry/"]);
	assert.equal(h.demoListSave.mock.calls.length, 0);
	assert.equal(h.navigateTo.mock.calls.length, 0);
	assert.ok(document.querySelector("[data-official-result]").textContent.includes("session expired"));
});

test("mount official edit: rejected Toolhub write shows an error without creating a draft", async () => {
	h.apiGet.mockResolvedValue({ id: 7, title: "Official", description: "old", tools: ["alpha"] });
	h.officialWriteAvailable.mockReturnValue(true);
	h.officialWrite.mockRejectedValue(new Error("permission denied"));
	const r = await lists.viewListEdit("7");
	document.body.innerHTML = r.html;
	r.mount();
	document.querySelector("#le-title").value = "Official edited";
	document.querySelector("[data-le-form]").dispatchEvent(new Event("submit", { cancelable: true }));
	assert.equal(h.officialWrite.mock.calls.length, 0);
	assert.ok(document.querySelector("[data-change-review]").textContent.includes("Official edited"));
	confirmChangeReview();
	await tick();
	assert.deepEqual(h.officialWrite.mock.calls[0], [
		"PUT",
		"/v1/write/lists/7/",
		{
			clientId: "7",
			title: "Official edited",
			description: "old",
			published: true,
			tools: ["alpha"],
			comment: "Published from Toolhub Evolved"
		}
	]);
	assert.equal(h.demoListSave.mock.calls.length, 0);
	assert.equal(h.navigateTo.mock.calls.length, 0);
	assert.ok(document.querySelector("[data-official-result]").textContent.includes("permission denied"));
});

test("mount official edit: successful write without returned id stays on the current list", async () => {
	h.apiGet.mockResolvedValue({ id: 7, title: "Official", description: "old", tools: ["alpha"] });
	h.officialWriteAvailable.mockReturnValue(true);
	h.officialWrite.mockResolvedValue({ result: "official", syncStatus: "official", toolhub: {} });
	const r = await lists.viewListEdit("7");
	document.body.innerHTML = r.html;
	r.mount();
	document.querySelector("#le-title").value = "Official edited";
	document.querySelector("[data-le-form]").dispatchEvent(new Event("submit", { cancelable: true }));
	assert.equal(h.officialWrite.mock.calls.length, 0);
	assert.ok(document.querySelector("[data-change-review]").textContent.includes("Official edited"));
	confirmChangeReview();
	await tick();
	assert.equal(h.demoListSave.mock.calls.length, 0);
	assert.equal(h.clearApiCache.mock.calls.length, 1);
	assert.deepEqual(h.navigateTo.mock.calls.at(-1), ["/lists/7"]);
});

test("mount local edit: signed-in submit reviews changes before publishing a local list", async () => {
	h.officialWriteAvailable.mockReturnValue(true);
	h.officialWrite.mockResolvedValue({ result: "official", syncStatus: "official", toolhub: { id: 42 } });
	mountEdit("demo-1", { id: "demo-1", title: "Local", description: "", tools: ["alpha"] });
	document.querySelector("#le-title").value = "Local edited";
	document.querySelector("[data-le-form]").dispatchEvent(new Event("submit", { cancelable: true }));
	assert.equal(h.officialWrite.mock.calls.length, 0);
	assert.ok(document.querySelector("[data-change-review]").textContent.includes("Local edited"));
	confirmChangeReview();
	await tick();
	assert.deepEqual(h.officialWrite.mock.calls[0].slice(0, 2), ["POST", "/v1/write/lists/"]);
	assert.deepEqual(h.navigateTo.mock.calls.at(-1), ["/lists/42"]);
});

test("mount edit: unchanged submit does not publish a no-op list update", async () => {
	h.officialWriteAvailable.mockReturnValue(true);
	mountEdit("demo-1", { id: "demo-1", title: "Local", description: "", tools: ["alpha"] });
	document.querySelector("[data-le-form]").dispatchEvent(new Event("submit", { cancelable: true }));
	await tick();
	assert.equal(h.officialWrite.mock.calls.length, 0);
	assert.equal(document.querySelector("[data-official-result]").textContent, "No changes to save.");
	assert.equal(document.querySelector("[data-change-review]").hidden, true);
});

test("mount edit: submit with empty title focuses title and does not save", () => {
	mountEdit("demo-1", { id: "demo-1", title: "", description: "", tools: [] });
	document.querySelector("#le-title").value = "   ";
	document.querySelector("[data-le-form]").dispatchEvent(new Event("submit", { cancelable: true }));
	assert.equal(h.demoListSave.mock.calls.length, 0);
	assert.equal(document.activeElement, document.querySelector("#le-title"));
});

test("mount edit: delete without Toolhub sign-in is blocked", () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: [] });
	document.querySelector("[data-le-delete]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	assert.equal(h.demoListDelete.mock.calls.length, 0);
	assert.equal(h.navigateTo.mock.calls.length, 0);
	assert.equal(
		document.querySelector("[data-official-result]").textContent,
		"Toolhub sign-in is required before saving lists."
	);
});

test("mount edit: failed local fallback delete keeps the list and explains the failure", async () => {
	h.officialWriteAvailable.mockReturnValue(true);
	h.officialWrite.mockRejectedValue(new Error("discard failed"));
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: [] });
	document.querySelector("[data-le-delete]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await tick();
	assert.deepEqual(h.officialWrite.mock.calls[0], ["DELETE", "/v1/write/lists/demo-1/fallback/"]);
	assert.equal(h.demoListDelete.mock.calls.length, 0);
	assert.equal(h.navigateTo.mock.calls.length, 0);
	assert.ok(document.querySelector("[data-official-result]").textContent.includes("discard failed"));
});

test("mount official edit: delete publishes to official Toolhub", async () => {
	h.apiGet.mockResolvedValue({ id: 7, title: "Official", description: "", tools: ["alpha"] });
	h.officialWriteAvailable.mockReturnValue(true);
	const r = await lists.viewListEdit("7");
	document.body.innerHTML = r.html;
	r.mount();
	document.querySelector("[data-le-delete]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await tick();
	assert.deepEqual(h.officialWrite.mock.calls[0], ["DELETE", "/v1/write/lists/7/"]);
	assert.equal(h.demoListDelete.mock.calls.length, 0);
	assert.equal(h.clearApiCache.mock.calls.length, 1);
	assert.deepEqual(h.navigateTo.mock.calls.at(-1), ["/lists"]);
});

test("mount official edit: rejected delete shows an error", async () => {
	h.apiGet.mockResolvedValue({ id: 7, title: "Official", description: "", tools: ["alpha"] });
	h.officialWriteAvailable.mockReturnValue(true);
	h.officialWrite.mockRejectedValue(new Error("permission denied"));
	const r = await lists.viewListEdit("7");
	document.body.innerHTML = r.html;
	r.mount();
	document.querySelector("[data-le-delete]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await tick();
	assert.deepEqual(h.officialWrite.mock.calls[0], ["DELETE", "/v1/write/lists/7/"]);
	assert.equal(h.demoListDelete.mock.calls.length, 0);
	assert.equal(h.clearApiCache.mock.calls.length, 0);
	assert.equal(h.navigateTo.mock.calls.length, 0);
	assert.ok(document.querySelector("[data-official-result]").textContent.includes("permission denied"));
});

test("mount create: no delete button", () => {
	mountEdit(null, { id: "new-1", title: "", description: "", tools: [] });
	assert.equal(document.querySelector("[data-le-delete]"), null);
});

/* ---- additional coverage: params, defaults, exact mount HTML ---- */

test("viewLists requests /lists/ with page_size 30", async () => {
	h.apiGet.mockResolvedValue({ results: [] });
	await lists.viewLists();
	assert.deepEqual(h.apiGet.mock.calls[0], ["/lists/", { page_size: "30" }]);
});

test("viewLists {} response → empty (exercises data.results || [])", async () => {
	h.apiGet.mockResolvedValue({});
	const r = await lists.viewLists();
	assert.equal(r.html, S.overview_empty);
});

test("viewList live requests the encoded list path", async () => {
	h.isDemoListId.mockReturnValue(false);
	h.apiGet.mockResolvedValue(RAW_LIST);
	await lists.viewList("a b");
	assert.deepEqual(h.apiGet.mock.calls[0], ["/lists/a%20b/"]);
});

test("viewList demo with falsy title falls back to Untitled list", async () => {
	h.isDemoListId.mockReturnValue(true);
	h.demoListGet.mockReturnValue({ id: "demo-1", title: "", description: "", tools: [] });
	h.getToolsByName.mockResolvedValue([]);
	const r = await lists.viewList("demo-1");
	assert.ok(r.html.includes(">Untitled list "), "untitled fallback rendered");
	assert.equal(r.title, "Untitled list — Toolhub");
});

test("viewListEdit(undefined) behaves as create (editing is false)", async () => {
	h.demoListNew.mockReturnValue({ id: "new-1", title: "", description: "", tools: [] });
	const r = lists.viewListEdit(undefined);
	assert.equal(r.title, "Create a list — Toolhub");
	assert.equal(h.demoListGet.mock.calls.length, 0, "demoListGet not consulted for create");
});

test("mount edit: tool rows render exact markup (icon buttons, disabled boundaries)", () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: ["a", "b", "c"] });
	expect("le_rows", document.querySelector("[data-le-tools]").innerHTML);
});

test("mount edit: search results render exact markup (in-list vs addable)", async () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: ["a"] });
	h.apiGet.mockResolvedValue({ results: [rawTool("a", { title: "A" }), rawTool("c", { title: "C" })] });
	document.querySelector("#le-q").value = "x";
	document.querySelector("[data-le-search]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await tick();
	expect("le_results", document.querySelector("[data-le-results]").innerHTML);
});

test("mount edit: requests /search/tools/ with q + page_size 8", async () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: [] });
	h.apiGet.mockResolvedValue({ results: [] });
	document.querySelector("#le-q").value = "maps";
	document.querySelector("[data-le-search]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await tick();
	assert.deepEqual(h.apiGet.mock.calls.at(-1), ["/search/tools/", { q: "maps", page_size: "8" }]);
});

test("mount edit: shows the Searching… placeholder synchronously", () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: [] });
	h.apiGet.mockReturnValue(new Promise(() => {})); // never resolves
	document.querySelector("#le-q").value = "maps";
	document.querySelector("[data-le-search]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	assert.equal(document.querySelector("[data-le-results]").innerHTML, '<p class="le__searching">Searching…</p>');
});

test("mount edit: added result button gets the check icon", async () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: [] });
	h.apiGet.mockResolvedValue({ results: [rawTool("c", { title: "C" })] });
	document.querySelector("#le-q").value = "c";
	document.querySelector("[data-le-search]").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await tick();
	const addC = document.querySelector('[data-add="c"]');
	addC.dispatchEvent(new MouseEvent("click", { bubbles: true }));
	// the "add" icon is swapped for the "check" icon (check path begins with M18.154)
	assert.ok(addC.querySelector(".icon path").getAttribute("d").startsWith("M18.154"), "check icon present");
	assert.ok(addC.classList.contains("is-in"));
});

test("mount edit: clicking a non-action spot in the first row is a no-op (no reorder, no re-render)", () => {
	mountEdit("demo-1", { id: "demo-1", title: "T", description: "", tools: ["a", "b"] });
	const tools = document.querySelector("[data-le-tools]");
	const firstRow = tools.querySelector('[data-tn="a"]');
	// click the tool-name span on the FIRST row: up||down is false → early return.
	// A `true` mutant would splice it down ([b,a]); dropping the early return would
	// re-render (replacing firstRow), so we also assert the original node survives.
	firstRow.querySelector(".le__tn").dispatchEvent(new MouseEvent("click", { bubbles: true }));
	const order = [...tools.querySelectorAll("[data-tn]")].map((li) => li.getAttribute("data-tn"));
	assert.deepEqual(order, ["a", "b"]);
	assert.equal(firstRow.isConnected, true, "list was not re-rendered for a no-op click");
});
