// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test, vi, beforeEach } from "vitest";
// The router is a pure dispatcher: every view module is mocked to a tagged spy so we can assert
// exactly which view a path selects and with which (decoded) argument, plus the sign-in gating.
// parseRoute stays real (driven by the real location); button stays real for errorHTML/loadingHTML.
import * as router from "../../public_html/views/router.js";
import * as home from "../../public_html/views/home.js";
import * as search from "../../public_html/views/search.js";
import * as tool from "../../public_html/views/tool.js";
import * as authors from "../../public_html/views/authors.js";
import * as accounts from "../../public_html/views/accounts.js";
import * as lists from "../../public_html/views/lists.js";
import * as toolforms from "../../public_html/views/toolforms.js";
import * as accountSettingsView from "../../public_html/views/account-settings.js";
import * as developerSettingsView from "../../public_html/views/developer-settings.js";
import * as myToolsView from "../../public_html/views/my-tools.js";
import * as recentView from "../../public_html/views/recent.js";
import * as membersView from "../../public_html/views/members.js";
import * as crawlerView from "../../public_html/views/crawler.js";
import * as auditView from "../../public_html/views/audit.js";
import * as staticViews from "../../public_html/views/static.js";
import * as styleguide from "../../public_html/views/styleguide.js";
import * as mcpServer from "../../public_html/views/mcp-server.js";
import * as session from "../../public_html/lib/core/session.js";
import * as store from "../../public_html/lib/core/store.js";

vi.mock("../../public_html/views/home.js", () => ({
	viewHome: vi.fn(() => ({ tag: "home" })),
	viewFeaturedTools: vi.fn(() => ({ tag: "featured-tools" }))
}));
vi.mock("../../public_html/views/search.js", () => ({ viewSearch: vi.fn(() => ({ tag: "search" })) }));
vi.mock("../../public_html/views/tool.js", () => ({
	viewTool: vi.fn((n) => ({ tag: "tool", n })),
	viewToolHistory: vi.fn((n) => ({ tag: "toolhistory", n })),
	viewToolDiff: vi.fn((n, from, to) => ({ tag: "diff", n, from, to }))
}));
vi.mock("../../public_html/views/authors.js", () => ({
	viewAuthor: vi.fn((n) => ({ tag: "author", n })),
	viewPeople: vi.fn(() => ({ tag: "people" })),
	viewPerson: vi.fn((n) => ({ tag: "person", n }))
}));
vi.mock("../../public_html/views/accounts.js", () => ({ viewAccounts: vi.fn(() => ({ tag: "accounts" })) }));
vi.mock("../../public_html/views/lists.js", () => ({
	viewLists: vi.fn(() => ({ tag: "lists" })),
	viewList: vi.fn((n) => ({ tag: "list", n })),
	viewMyLists: vi.fn(() => ({ tag: "mylists" })),
	viewFavorites: vi.fn(() => ({ tag: "favorites" })),
	viewListEdit: vi.fn((n) => ({ tag: "listedit", n }))
}));
vi.mock("../../public_html/views/toolforms.js", () => ({
	viewToolForm: vi.fn((n) => ({ tag: "toolform", n })),
	viewAddTools: vi.fn(() => ({ tag: "addtools" })),
	viewAnnotationsEdit: vi.fn((n) => ({ tag: "annotations", n }))
}));
vi.mock("../../public_html/views/account-settings.js", () => ({
	viewAccountSettings: vi.fn(() => ({ tag: "account" }))
}));
vi.mock("../../public_html/views/developer-settings.js", () => ({
	viewDeveloperSettings: vi.fn(() => ({ tag: "developer" }))
}));
vi.mock("../../public_html/views/my-tools.js", () => ({ viewMyTools: vi.fn(() => ({ tag: "mytools" })) }));
vi.mock("../../public_html/views/static.js", async (importOriginal) => {
	const actual = await importOriginal();
	return {
		...actual, // keep the real STATIC object so STATIC[slug] lookups work
		prosePage: vi.fn((title, body) => ({ tag: "prose", title, body })),
		signInPage: vi.fn((title, lead) => ({ tag: "signin", title, lead })),
		viewNotFound: vi.fn(() => ({ tag: "notfound" })),
		viewStatic: vi.fn((slug) => ({ tag: "static", slug })),
		viewApiDocs: vi.fn(() => ({ tag: "apidocs" })),
		viewContribute: vi.fn(() => ({ tag: "contribute" }))
	};
});
vi.mock("../../public_html/views/experiments.js", () => ({ viewExperiments: vi.fn(() => ({ tag: "experiments" })) }));
vi.mock("../../public_html/views/graph.js", () => ({ viewGraph: vi.fn(() => ({ tag: "graph" })) }));
vi.mock("../../public_html/views/styleguide.js", () => ({ viewStyleguide: vi.fn(() => ({ tag: "styleguide" })) }));
vi.mock("../../public_html/views/mcp-server.js", () => ({
	viewMcpServer: vi.fn(() => ({ tag: "mcp-server" }))
}));
vi.mock("../../public_html/views/recent.js", () => ({ viewRecent: vi.fn(() => ({ tag: "recent" })) }));
vi.mock("../../public_html/views/members.js", () => ({ viewMembers: vi.fn(() => ({ tag: "members" })) }));
vi.mock("../../public_html/views/crawler.js", () => ({ viewCrawler: vi.fn(() => ({ tag: "crawler" })) }));
vi.mock("../../public_html/views/userscripts.js", () => ({
	viewUserScripts: vi.fn(() => ({ tag: "userscripts" }))
}));
vi.mock("../../public_html/views/audit.js", () => ({
	viewAudit: vi.fn(() => ({ tag: "audit" })),
	targetHref: vi.fn(() => null)
}));
vi.mock("../../public_html/lib/core/session.js", async (importOriginal) => {
	const actual = await importOriginal();
	return { ...actual, serverSessionResolved: vi.fn(() => true), signedIn: vi.fn() };
});
vi.mock("../../public_html/lib/core/store.js", async (importOriginal) => {
	const actual = await importOriginal();
	return { ...actual, isDemoListId: vi.fn() };
});
/* static.js is imported on demand now, so a render that lands on one of its
   pages needs a few microtask turns before the mocked view is reached. */
const flushModuleLoad = async () => {
	for (let i = 0; i < 50; i += 1) await Promise.resolve();
};
/* Flush microtasks until `check` is satisfied, so a test can wait on the module
   load without guessing how many turns it takes. */
const flushUntil = async (check) => {
	for (let i = 0; i < 200; i += 1) {
		if (check()) return true;
		await Promise.resolve();
	}
	return check();
};
const at = (path) => {
	window.history.replaceState({}, "", path);
	return router.dispatch();
};

beforeEach(() => {
	vi.clearAllMocks();
	session.serverSessionResolved.mockReturnValue(true);
	session.signedIn.mockReturnValue(false);
});

test("route module loading retries and rejects when both attempts stall", async () => {
	vi.useFakeTimers();
	try {
		const first = vi.fn(() => new Promise(() => {}));
		const retry = vi.fn(() => new Promise(() => {}));
		const pending = router.loadRouteModule("./stalled.js", first, retry);

		await vi.advanceTimersByTimeAsync(router.ROUTE_MODULE_TIMEOUT_MS);
		assert.equal(first.mock.calls.length, 1);
		assert.equal(retry.mock.calls.length, 1);
		const rejection = assert.rejects(pending, /Route module load timed out/);
		await vi.advanceTimersByTimeAsync(router.ROUTE_MODULE_TIMEOUT_MS);
		await rejection;
	} finally {
		vi.useRealTimers();
	}
});

/* ---- dispatch: simple routes ------------------------------------------- */

test('dispatch "/" → viewHome', async () => {
	const v = await at("/");
	assert.equal(home.viewHome.mock.calls.length, 1);
	assert.deepEqual(v, { tag: "home" });
});

test("dispatch /user/login and /user/logout → signInPage with their copy", async () => {
	await at("/user/login");
	assert.deepEqual(staticViews.signInPage.mock.calls[0], [
		"Sign in",
		"Sign in to save favourites, build lists, and edit tool information."
	]);

	await at("/user/logout");
	assert.deepEqual(staticViews.signInPage.mock.calls[1], [
		"Signed out",
		"You are signed out of this Toolhub prototype."
	]);
});

test("dispatch /user/<other> is not a sign-in route → viewNotFound", async () => {
	// Guards the `seg[1] === "logout"` check from collapsing to `true`.
	const v = await at("/user/profile");
	assert.deepEqual(v, { tag: "notfound" });
	assert.equal(staticViews.signInPage.mock.calls.length, 0);
});

test("dispatch /<other>/create is neither the tools nor lists create route → viewNotFound", async () => {
	// Guards the `seg[0] === "lists"` checks (lines 108 & 115) from collapsing to `true`.
	const v = await at("/widgets/create");
	assert.deepEqual(v, { tag: "notfound" });
	assert.equal(staticViews.signInPage.mock.calls.length, 0);
	assert.equal(lists.viewList.mock.calls.length, 0);
});

test("dispatch /search and /search/foo → viewSearch", async () => {
	await at("/search");
	await at("/search/foo");
	assert.equal(search.viewSearch.mock.calls.length, 2);
});

test("dispatch /by/<name> → viewAuthor with the decoded name", async () => {
	const v = await at("/by/Ada%20Lovelace");
	assert.deepEqual(authors.viewAuthor.mock.calls[0], ["Ada Lovelace"]);
	assert.deepEqual(v, { tag: "author", n: "Ada Lovelace" });
});

test("dispatch Community directory views and immutable person details", async () => {
	assert.deepEqual(await at("/people"), { tag: "people" });
	assert.deepEqual(await at("/people?view=contributors&q=Ada"), { tag: "people" });
	assert.deepEqual(await at("/people?view=accounts&q=Ada"), { tag: "people" });
	assert.deepEqual(await at("/people?q=Ada&account=42"), { tag: "accounts" });
	assert.deepEqual(await at("/people/person%2042"), { tag: "person", n: "person 42" });
	assert.equal(authors.viewPeople.mock.calls.length, 3);
	assert.equal(accounts.viewAccounts.mock.calls.length, 1);
});

/* ---- dispatch: tools --------------------------------------------------- */

test("dispatch /tools/create redirects to My tools", async () => {
	const redirect = await at("/tools/create");
	assert.equal(redirect.title, "Redirecting - Toolhub");
	assert.match(redirect.html, /account-records__table skeleton-table/);
	assert.equal(toolforms.viewToolForm.mock.calls.length, 0);
	redirect.mount?.();
});

test("dispatch /tools/<name> → viewTool with decoded name", async () => {
	const v = await at("/tools/My%2FTool");
	assert.deepEqual(tool.viewTool.mock.calls[0], ["My/Tool"]);
	assert.deepEqual(v, { tag: "tool", n: "My/Tool" });
});

test("dispatch /tools/<name>/edit gates behind sign-in", async () => {
	await at("/tools/Foo/edit");
	assert.deepEqual(staticViews.signInPage.mock.calls[0], [
		"Edit tool",
		"Edit this tool's core information — title, description, URL and more. Only the owner or an administrator can change core data."
	]);

	session.signedIn.mockReturnValue(true);
	await at("/tools/Foo%20Bar/edit");
	assert.deepEqual(toolforms.viewToolForm.mock.calls[0], ["Foo Bar"]);
});

test("dispatch /tools/<name>/edit-annotations gates behind sign-in", async () => {
	await at("/tools/Foo/edit-annotations");
	assert.deepEqual(staticViews.signInPage.mock.calls[0], [
		"Edit annotations",
		"Add or refine community annotations for this tool — audiences, tasks and more."
	]);

	session.signedIn.mockReturnValue(true);
	await at("/tools/Bar%20Baz/edit-annotations");
	assert.deepEqual(toolforms.viewAnnotationsEdit.mock.calls[0], ["Bar Baz"]);
});

test("dispatch /tools/<name>/history → history, with two revision ids → diff", async () => {
	await at("/tools/Foo/history");
	assert.deepEqual(tool.viewToolHistory.mock.calls[0], ["Foo"]);
	assert.equal(tool.viewToolDiff.mock.calls.length, 0);

	await at("/tools/Foo/history/41/42");
	assert.deepEqual(tool.viewToolDiff.mock.calls[0], ["Foo", "41", "42"]);
});

test("dispatch /tools/<name>/history/<one id> → history, never a half-specified diff", async () => {
	// A diff needs both sides. One id names no comparison, so the route falls
	// back to the history it came from rather than fetching a nonsense pair.
	await at("/tools/Foo/history/42");
	assert.deepEqual(tool.viewToolHistory.mock.calls[0], ["Foo"]);
	assert.equal(tool.viewToolDiff.mock.calls.length, 0);
});

/* ---- dispatch: lists --------------------------------------------------- */

test("dispatch /lists/create gates behind sign-in", async () => {
	await at("/lists/create");
	assert.deepEqual(staticViews.signInPage.mock.calls[0], [
		"Create a list",
		"Create a new list to group and share useful tools."
	]);

	session.signedIn.mockReturnValue(true);
	await at("/lists/create");
	assert.deepEqual(lists.viewListEdit.mock.calls[0], [null]);
});

test("dispatch /lists/<id> → viewList with decoded id", async () => {
	const v = await at("/lists/abc%20123");
	assert.deepEqual(lists.viewList.mock.calls[0], ["abc 123"]);
	assert.deepEqual(v, { tag: "list", n: "abc 123" });
});

test("dispatch /lists/<id>/edit: signed-out → sign-in fallback", async () => {
	await at("/lists/abc/edit");
	assert.deepEqual(staticViews.signInPage.mock.calls[0], [
		"Edit list",
		"Edit this list's title, description and tools."
	]);
	assert.equal(lists.viewListEdit.mock.calls.length, 0);
});

test("dispatch /lists/<id>/edit: signed-in lists use the editor for local and official ids", async () => {
	session.signedIn.mockReturnValue(true);

	store.isDemoListId.mockReturnValue(true);
	await at("/lists/demo%201/edit");
	assert.deepEqual(lists.viewListEdit.mock.calls[0], ["demo 1"]); // decoded for the editor
	assert.equal(staticViews.signInPage.mock.calls.length, 0);

	vi.clearAllMocks();
	session.signedIn.mockReturnValue(true);
	store.isDemoListId.mockReturnValue(false);
	await at("/lists/real/edit");
	assert.deepEqual(lists.viewListEdit.mock.calls[0], ["real"]);
	assert.equal(staticViews.signInPage.mock.calls.length, 0);
	assert.equal(store.isDemoListId.mock.calls.length, 0);
});

test("dispatch /lists/<id>/history → prosePage with the live-site note", async () => {
	const v = await at("/lists/abc/history");
	assert.deepEqual(staticViews.prosePage.mock.calls[0], [
		"List history",
		'<p>Revision history for this list is available on the <a href="https://toolhub.wikimedia.org/" target="_blank" rel="noopener nofollow">live site</a>.</p>'
	]);
	assert.deepEqual(v, { tag: "prose", title: "List history", body: staticViews.prosePage.mock.calls[0][1] });
});

/* ---- dispatch: ROUTES table ------------------------------------------- */

test("dispatch routes the ungated ROUTES entries to their views", async () => {
	assert.deepEqual(await at("/featured-tools"), { tag: "featured-tools" });
	assert.deepEqual(await at("/lists"), { tag: "lists" });
	assert.deepEqual(await at("/published-lists"), { tag: "lists" });
	// Real page modules are lazy-loaded (dynamic import), so dispatch returns a
	// Promise<View> for them — render() awaits it the same way.
	assert.deepEqual(await at("/graph"), { tag: "graph" });
	assert.deepEqual(await at("/recent"), { tag: "recent" });
	assert.deepEqual(await at("/members"), { tag: "members" });
	assert.deepEqual(await at("/crawler-history"), { tag: "crawler" });
	assert.deepEqual(await at("/userscripts"), { tag: "userscripts" });
	assert.deepEqual(await at("/audit-logs"), { tag: "audit" });
	assert.deepEqual(await at("/api-docs"), { tag: "apidocs" });
	assert.deepEqual(await at("/contribute"), { tag: "contribute" });
	assert.deepEqual(await at("/experiments"), { tag: "experiments" });
	assert.deepEqual(await at("/mcp-server"), { tag: "mcp-server" });
	assert.deepEqual(await at("/styleguide"), { tag: "styleguide" });
	assert.equal(lists.viewLists.mock.calls.length, 2); // lists + published-lists
	assert.equal(recentView.viewRecent.mock.calls.length, 1);
	assert.equal(membersView.viewMembers.mock.calls.length, 1);
	assert.equal(crawlerView.viewCrawler.mock.calls.length, 1);
	assert.equal(auditView.viewAudit.mock.calls.length, 1);
	assert.equal(mcpServer.viewMcpServer.mock.calls.length, 1);
});

test("dispatch ROUTES sign-in stubs use their exact copy", async () => {
	await at("/login");
	assert.deepEqual(staticViews.signInPage.mock.calls[0], [
		"Sign in",
		"Sign in to save favourites, build lists, and edit tool information."
	]);
});

test("dispatch gated ROUTES entries: signed-out → sign-in copy", async () => {
	await at("/my-lists");
	assert.deepEqual(staticViews.signInPage.mock.calls[0], ["Your lists", "See and manage the lists you've created."]);
	assert.equal(lists.viewMyLists.mock.calls.length, 0);

	vi.clearAllMocks();
	session.signedIn.mockReturnValue(false);
	await at("/favorites");
	assert.deepEqual(staticViews.signInPage.mock.calls[0], ["Favorites", "Your saved tools, all in one place."]);

	vi.clearAllMocks();
	session.signedIn.mockReturnValue(false);
	await at("/preferences");
	assert.deepEqual(staticViews.signInPage.mock.calls[0], [
		"Preferences",
		"Manage Evolved-specific preferences and local account data."
	]);

	vi.clearAllMocks();
	session.signedIn.mockReturnValue(false);
	await at("/developer-settings");
	assert.deepEqual(staticViews.signInPage.mock.calls[0], [
		"Developer settings",
		"Manage Evolved developer features for this Toolhub sign-in."
	]);

	vi.clearAllMocks();
	session.signedIn.mockReturnValue(false);
	await at("/my-tools");
	assert.deepEqual(staticViews.signInPage.mock.calls[0], [
		"My tools",
		"View Toolhub tools maintained by this account."
	]);
});

test("dispatch gated routes: unresolved auth → account loading page", async () => {
	session.serverSessionResolved.mockReturnValue(false);
	session.signedIn.mockReturnValue(false);

	const routes = [
		["/my-lists", "Your lists"],
		["/favorites", "Favorites"],
		["/preferences", "Preferences"],
		["/developer-settings", "Developer settings"],
		["/my-tools", "My tools"],
		["/tools/example/edit", "Edit tool"],
		["/tools/example/edit-annotations", "Edit annotations"],
		["/lists/create", "Create a list"],
		["/lists/example/edit", "Edit list"]
	];

	for (const [path, title] of routes) {
		const view = await at(path);
		assert.equal(view.title, `${title} - Toolhub`);
		assert.ok(view.html.includes(title), path);
		assert.ok(view.html.includes("Loading your Toolhub account"), path);
	}
	assert.equal(staticViews.signInPage.mock.calls.length, 0);
	assert.equal(myToolsView.viewMyTools.mock.calls.length, 0);
});

test("dispatch gated ROUTES entries: signed-in → their real views", async () => {
	session.signedIn.mockReturnValue(true);
	assert.deepEqual(await at("/my-lists"), { tag: "mylists" });
	assert.deepEqual(await at("/favorites"), { tag: "favorites" });
	const redirect = await at("/add-or-remove-tools");
	assert.equal(redirect.title, "Redirecting - Toolhub");
	assert.match(redirect.html, /account-records__table skeleton-table/);
	redirect.mount();
	assert.deepEqual(await at("/preferences"), { tag: "account" });
	assert.deepEqual(await at("/developer-settings"), { tag: "developer" });
	assert.deepEqual(await at("/my-tools"), { tag: "mytools" });
	assert.equal(staticViews.signInPage.mock.calls.length, 0);
	assert.equal(accountSettingsView.viewAccountSettings.mock.calls.length, 1);
	assert.equal(developerSettingsView.viewDeveloperSettings.mock.calls.length, 1);
	assert.equal(myToolsView.viewMyTools.mock.calls.length, 1);
	assert.deepEqual(window.location.pathname, "/my-tools");
});

test("dispatch /account redirects to Preferences", async () => {
	const redirect = await at("/account");
	assert.equal(redirect.title, "Redirecting - Toolhub");
	assert.match(redirect.html, /account-records__table skeleton-table/);
	redirect.mount();
	assert.deepEqual(window.location.pathname, "/preferences");
});

/* ---- dispatch: STATIC + fallback -------------------------------------- */

test("dispatch a STATIC slug → viewStatic; an unknown slug → viewNotFound", async () => {
	const v = await at("/about");
	assert.deepEqual(staticViews.viewStatic.mock.calls[0], ["about"]);
	assert.deepEqual(v, { tag: "static", slug: "about" });

	const nf = await at("/this-route-does-not-exist");
	assert.deepEqual(nf, { tag: "notfound" });
	assert.equal(staticViews.viewNotFound.mock.calls.length, 1);
});

test.each(["/constructor", "/toString", "/__proto__"])(
	"dispatch treats an inherited object property at %s as an unknown route",
	async (path) => {
		assert.deepEqual(await at(path), { tag: "notfound" });
	}
);

/* ---- requireSignIn / setSignInFallback -------------------------------- */

test("requireSignIn runs the view when signed in, else the fallback with title/lead", async () => {
	const viewFn = vi.fn(() => ({ tag: "ok" }));

	session.signedIn.mockReturnValue(true);
	assert.deepEqual(router.requireSignIn(viewFn, "T", "L"), { tag: "ok" });
	assert.equal(viewFn.mock.calls.length, 1);
	assert.equal(staticViews.signInPage.mock.calls.length, 0);

	// The sign-in page lives in static.js, which is now imported on demand, so
	// the gate resolves asynchronously. dispatch() is awaited by render(), so a
	// Promise here is the same contract every other route already has.
	session.signedIn.mockReturnValue(false);
	const out = await router.requireSignIn(viewFn, "T", "L");
	assert.equal(viewFn.mock.calls.length, 1); // not called again
	assert.deepEqual(staticViews.signInPage.mock.calls[0], ["T", "L"]);
	assert.deepEqual(out, { tag: "signin", title: "T", lead: "L" });
});

test("setSignInFallback swaps the gate's fallback function", () => {
	const custom = vi.fn(() => ({ tag: "custom" }));
	router.setSignInFallback(custom);
	session.signedIn.mockReturnValue(false);
	try {
		const out = router.requireSignIn(vi.fn(), "X", "Y");
		assert.deepEqual(custom.mock.calls[0], ["X", "Y"]);
		assert.deepEqual(out, { tag: "custom" });
		assert.equal(staticViews.signInPage.mock.calls.length, 0);
	} finally {
		// Restore the production fallback so later tests still gate via signInPage.
		router.setSignInFallback(staticViews.signInPage);
	}
});

/* ---- setActiveNav / navHrefMatches ------------------------------------ */

function buildNav() {
	document.body.innerHTML = `
		<nav id="nav-links">
			<a href="/">Home</a>
			<a href="/search">Search</a>
			<a href="/lists">Lists</a>
			<a href="/graph">Graph</a>
			<a href="/about" aria-current="page">About</a>
		</nav>
		<nav id="nav-mobile"><a href="/search">SearchM</a></nav>`;
}
const activeHrefs = (navSel) =>
	[...document.querySelectorAll(`${navSel} a`)]
		.filter((a) => a.classList.contains("is-active"))
		.map((a) => a.getAttribute("href"));

test("setActiveNav marks the section link active by prefix and exact match", () => {
	buildNav();
	window.history.replaceState({}, "", "/search/wikidata");
	router.setActiveNav();
	assert.deepEqual(activeHrefs("#nav-links"), ["/search"]); // prefix match /search/
	assert.equal(document.querySelector('#nav-links a[href="/search"]').getAttribute("aria-current"), "page");
	// The mobile nav is processed too (covers the "#nav-mobile" selector).
	assert.deepEqual(activeHrefs("#nav-mobile"), ["/search"]);
	// A previously aria-current link that no longer matches is cleared.
	assert.equal(document.querySelector('#nav-links a[href="/about"]').hasAttribute("aria-current"), false);

	// Exact "/search" matches via the first operand (kills `pathHash === "/search"`).
	window.history.replaceState({}, "", "/search");
	router.setActiveNav();
	assert.deepEqual(activeHrefs("#nav-links"), ["/search"]);

	window.history.replaceState({}, "", "/lists");
	router.setActiveNav();
	assert.deepEqual(activeHrefs("#nav-links"), ["/lists"]);

	// Prefix "/lists/…" needs the dedicated `/lists` branch + startsWith (kills 147).
	window.history.replaceState({}, "", "/lists/wikidata");
	router.setActiveNav();
	assert.deepEqual(activeHrefs("#nav-links"), ["/lists"]);

	window.history.replaceState({}, "", "/graph/x");
	router.setActiveNav();
	assert.deepEqual(activeHrefs("#nav-links"), ["/graph"]);

	// Exact "/graph" matches via the first operand (kills `pathHash === "/graph"`).
	window.history.replaceState({}, "", "/graph");
	router.setActiveNav();
	assert.deepEqual(activeHrefs("#nav-links"), ["/graph"]);

	window.history.replaceState({}, "", "/about");
	router.setActiveNav();
	assert.deepEqual(activeHrefs("#nav-links"), ["/about"]); // else-branch exact match
});

test("setActiveNav does not match a look-alike prefix and only marks the first match", () => {
	buildNav();
	window.history.replaceState({}, "", "/searchx");
	router.setActiveNav();
	assert.deepEqual(activeHrefs("#nav-links"), []); // "/searchx" is not "/search" nor "/search/…"

	// Two identical matching links: only the first becomes active (currentSet guard).
	document.body.innerHTML = `<nav id="nav-links"><a href="/lists">A</a><a href="/lists">B</a></nav>`;
	window.history.replaceState({}, "", "/lists");
	router.setActiveNav();
	const links = [...document.querySelectorAll("#nav-links a")];
	assert.equal(links[0].classList.contains("is-active"), true);
	assert.equal(links[1].classList.contains("is-active"), false);
});

/* ---- render / commitView / errorHTML / loadingHTML -------------------- */

test("loadingHTML renders a skeleton for every route and never a visible spinner", () => {
	// No route drops to a spinner-and-sentence any more: unknown paths and the
	// home page get the generic page skeleton, and the status text that stays
	// for assistive tech is visually hidden.
	assert.doesNotMatch(router.loadingHTML(), /class="spinner"/);
	assert.match(router.loadingHTML(), /route-loading--page/);
	assert.match(router.loadingHTML("/"), /route-loading--page/);
	assert.match(router.loadingHTML("/api-docs"), /route-loading--page/);
	assert.match(router.loadingHTML("/"), /class="route-loading__label visually-hidden"/);
	assert.match(router.loadingHTML("/search"), /class="route-loading__label visually-hidden"/);
	assert.match(router.loadingHTML("/search"), /route-loading--search/);
	assert.match(router.loadingHTML("/search"), /skeleton-grid--tool/);
	assert.match(router.loadingHTML("/tools/example"), /route-loading--tool/);
	assert.match(router.loadingHTML("/recent"), /route-loading--table/);
	assert.match(router.loadingHTML("/my-tools"), /account-records__table skeleton-table/);
	assert.match(router.loadingHTML("/crawler-history"), /runs skeleton-table/);
	assert.match(router.loadingHTML("/audit-logs"), /Loading audit logs/);
	assert.equal(
		router.errorHTML(new Error("oops")),
		'<div class="container page errorpage"><h1>Couldn\'t load the local catalog</h1>\n\t<p class="prose">The local catalog replica could not be read (oops).</p>\n\t<a class="btn btn--primary btn--md" href="/">Back to home</a></div>'
	);
	// `(e && e.message) || e`: an object without message falls back to e; a nullish e → String(e).
	assert.match(router.errorHTML({ message: "hi" }), /read \(hi\)/);
	assert.match(router.errorHTML(null), /read \(null\)/);
});

const deferred = () => {
	let resolve;
	const promise = new Promise((r) => (resolve = r));
	return { promise, resolve };
};
const settleDynamicImports = async (opts = {}) => {
	if (!opts.fakeTimers && typeof vi.dynamicImportSettled === "function") await vi.dynamicImportSettled();
	await Promise.resolve();
	await Promise.resolve();
};

test("render: first load shows the spinner, then commits, sets on-home and focuses the h1", async () => {
	// This is the first render() in the file, so lastPath is still null.
	assert.equal(router.lastPath, null);
	document.body.innerHTML = '<main id="view" aria-busy="false"></main>';
	window.history.replaceState({}, "", "/");
	const d = deferred();
	const mount = vi.fn();
	home.viewHome.mockReturnValue(d.promise);
	const scrollSpy = vi.spyOn(window, "scrollTo").mockImplementation(() => {});
	const focusSpy = vi.spyOn(HTMLElement.prototype, "focus"); // calls through, records args
	const navBefore = router.navSeq;
	let routeStartEvents = 0;
	let routeEndEvents = 0;
	const onRouteStart = () => {
		routeStartEvents += 1;
	};
	const onRouteEnd = () => {
		routeEndEvents += 1;
	};
	document.addEventListener("toolhub:route-render-start", onRouteStart);
	document.addEventListener("toolhub:route-render-end", onRouteEnd);

	try {
		const p = router.render();
		const viewEl = document.querySelector("#view");
		assert.equal(routeStartEvents, 1);
		assert.equal(routeEndEvents, 0);
		// lastPath === null → loadingHTML swapped in immediately.
		assert.equal(viewEl.innerHTML, router.loadingHTML());
		assert.equal(viewEl.getAttribute("aria-busy"), "true");

		await settleDynamicImports();
		d.resolve({ title: "Home — Toolhub", html: '<div><h1 id="hh">Home</h1></div>', mount });
		await p;

		// commitView set the html, then focus added tabindex="-1" to the <h1>.
		assert.equal(viewEl.innerHTML, '<div><h1 id="hh" tabindex="-1">Home</h1></div>');
		assert.equal(viewEl.getAttribute("aria-busy"), "false");
		assert.equal(document.body.classList.contains("on-home"), true);
		assert.equal(document.title, "Home — Toolhub");
		assert.equal(mount.mock.calls.length, 1);
		assert.equal(routeEndEvents, 1);
		assert.equal(router.lastPath, "/");
		assert.equal(router.navSeq, navBefore + 1); // ++navSeq (kills the -- mutant)
		// Focus moved to the view's <h1>, and the page scrolled to the top.
		const h1 = document.querySelector("#hh");
		assert.equal(h1.getAttribute("tabindex"), "-1");
		assert.equal(document.activeElement, h1);
		assert.deepEqual(scrollSpy.mock.calls.at(-1), [{ top: 0, behavior: "auto" }]);
		assert.deepEqual(focusSpy.mock.calls.at(-1), [{ preventScroll: true }]);
	} finally {
		document.removeEventListener("toolhub:route-render-start", onRouteStart);
		document.removeEventListener("toolhub:route-render-end", onRouteEnd);
		scrollSpy.mockRestore();
		focusSpy.mockRestore();
	}
});

test("render: a same-path repaint preserves open disclosures without a spinner or refocus", async () => {
	document.body.innerHTML =
		'<main id="view" aria-busy="false"><details data-route-disclosure="tool-authors:demo" open><summary>Old authors</summary></details></main>';
	window.history.replaceState({}, "", "/"); // same as lastPath "/"
	const d = deferred();
	home.viewHome.mockReturnValue(d.promise);
	const viewEl = document.querySelector("#view");

	const p = router.render();
	// path === lastPath → the busy/loading block is skipped entirely: the old content stays
	// and aria-busy is never flipped to "true" (kills `if (path !== lastPath)` → `if (true)`).
	assert.match(viewEl.innerHTML, /Old authors/);
	assert.equal(viewEl.getAttribute("aria-busy"), "false");

	// title "" → falls back to "Toolhub"; no mount; no <h1> → focus falls back to the view element.
	await settleDynamicImports();
	d.resolve({
		title: "",
		html: '<details data-route-disclosure="tool-authors:demo"><summary>New authors</summary></details><details data-route-disclosure="tool-authors:other"><summary>Other</summary></details>'
	});
	await p;
	assert.equal(document.querySelector('[data-route-disclosure="tool-authors:demo"]').open, true);
	assert.equal(document.querySelector('[data-route-disclosure="tool-authors:other"]').open, false);
	assert.equal(document.title, "Toolhub");
	assert.equal(viewEl.getAttribute("tabindex"), null); // path === lastPath → no re-focus
});

test("render: a slow navigation to a new path swaps in the spinner after the delay", async () => {
	vi.useFakeTimers();
	try {
		document.body.innerHTML = '<main id="view" aria-busy="false">KEEP</main>';
		window.history.replaceState({}, "", "/search");
		const d = deferred();
		search.viewSearch.mockReturnValue(d.promise);
		const viewEl = document.querySelector("#view");

		const p = router.render();
		// lastPath !== null and slow → the current page is kept until the delay elapses.
		assert.equal(viewEl.innerHTML, "KEEP");
		assert.equal(viewEl.getAttribute("aria-busy"), "true");

		await settleDynamicImports({ fakeTimers: true });
		vi.advanceTimersByTime(250);
		assert.equal(viewEl.innerHTML, router.loadingHTML("/search"));

		d.resolve({ title: "Search — Toolhub", html: "<div><h1>S</h1></div>" });
		await p;
		assert.equal(viewEl.innerHTML, '<div><h1 tabindex="-1">S</h1></div>');
		assert.equal(router.lastPath, "/search");
		assert.equal(document.body.classList.contains("on-home"), false); // not "/"
	} finally {
		vi.useRealTimers();
	}
});

test("render: a superseded navigation neither flashes its spinner nor commits", async () => {
	vi.useFakeTimers();
	try {
		document.body.innerHTML = '<main id="view" aria-busy="false">START</main>';
		const viewEl = document.querySelector("#view");

		// Navigation A (slow) to /api-docs.
		window.history.replaceState({}, "", "/api-docs");
		const dA = deferred();
		staticViews.viewApiDocs.mockReturnValue(dA.promise);
		const pA = router.render();
		await flushModuleLoad();

		// Navigation B (also slow) to /contribute supersedes A before A resolves.
		window.history.replaceState({}, "", "/contribute");
		const dB = deferred();
		staticViews.viewContribute.mockReturnValue(dB.promise);
		const pB = router.render();
		await flushModuleLoad();

		// B resolves first and commits.
		dB.resolve({ title: "Contribute — Toolhub", html: "<div>CONTRIBUTE</div>" });
		await pB;
		assert.equal(viewEl.innerHTML, "<div>CONTRIBUTE</div>");

		// A's spinner timer fires now, but seq !== navSeq → it must NOT replace the page.
		vi.advanceTimersByTime(250);
		assert.equal(viewEl.innerHTML, "<div>CONTRIBUTE</div>");

		// A finally resolves, but being superseded it returns without committing.
		dA.resolve({ title: "API docs — Toolhub", html: "<div>API</div>" });
		await pA;
		assert.equal(viewEl.innerHTML, "<div>CONTRIBUTE</div>");
	} finally {
		vi.useRealTimers();
	}
});

test("render: waits for declared route styles before committing the view", async () => {
	document.body.innerHTML = '<main id="view" aria-busy="false"></main>';
	window.history.replaceState({}, "", "/api-docs");
	staticViews.viewApiDocs.mockReturnValue({
		title: "API docs — Toolhub",
		html: "<div><h1>API docs</h1></div>",
		styles: ["data:text/css,.route-test{}"]
	});
	const viewEl = document.querySelector("#view");

	// Scoped to this sheet's href, not just any route style: loading a route
	// module now prefetches that route's own stylesheet, so links left in the
	// head by earlier tests would otherwise be the ones found here.
	const selector = 'link[data-route-style][href="data:text/css,.route-test{}"]';
	const p = router.render();
	await flushUntil(() => document.querySelector(selector));
	const link = document.querySelector(selector);

	assert.ok(link);
	assert.doesNotMatch(viewEl.innerHTML, /API docs/);

	link.dispatchEvent(new Event("load"));
	await p;
	assert.match(viewEl.innerHTML, /API docs/);
});

test.each(["error", "timeout"])("render: requests a fresh stylesheet after a load %s", async (failure) => {
	vi.useFakeTimers();
	const href = `data:text/css,.route-retry-${failure}{}`;
	const selector = `link[data-route-style][href="${href}"]`;
	try {
		document.body.innerHTML = '<main id="view" aria-busy="false"></main>';
		window.history.replaceState({}, "", "/api-docs");
		staticViews.viewApiDocs.mockReturnValue({
			title: "API docs — Toolhub",
			html: "<div><h1>API docs</h1></div>",
			styles: [href]
		});

		const firstRender = router.render();
		await flushUntil(() => document.querySelector(selector));
		const firstLink = document.querySelector(selector);
		assert.ok(firstLink);
		vi.spyOn(firstLink, "sheet", "get").mockReturnValue(null);
		if (failure === "error") firstLink.dispatchEvent(new Event("error"));
		else vi.advanceTimersByTime(2000);
		await firstRender;
		assert.match(document.querySelector("#view").innerHTML, /API docs/);
		assert.equal(firstLink.isConnected, true);

		const retryRender = router.render();
		assert.ok(await flushUntil(() => document.querySelector(selector) !== firstLink));
		const retryLink = document.querySelector(selector);
		assert.ok(retryLink);
		assert.equal(firstLink.isConnected, false);

		const parallelRender = router.render();
		await flushModuleLoad();
		assert.equal(document.querySelectorAll(selector).length, 1);
		retryLink.dispatchEvent(new Event("load"));
		await Promise.all([retryRender, parallelRender]);

		await router.render();
		assert.equal(document.querySelector(selector), retryLink);
	} finally {
		document.querySelector(selector)?.remove();
		vi.useRealTimers();
	}
});

test("render: a dispatch failure commits the error page", async () => {
	document.body.innerHTML = '<main id="view" aria-busy="false"></main>';
	window.history.replaceState({}, "", "/styleguide");
	styleguide.viewStyleguide.mockImplementation(() => {
		throw new Error("boom");
	});
	const viewEl = document.querySelector("#view");

	await router.render();
	assert.equal(document.title, "Error — Toolhub");
	assert.match(viewEl.innerHTML, /Couldn't load the local catalog/);
	assert.match(viewEl.innerHTML, /read \(boom\)/);
	assert.match(viewEl.innerHTML, /Back to home/);
});
