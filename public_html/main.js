// SPDX-License-Identifier: GPL-3.0-or-later
import { $ } from "./lib/core/dom.js";
import { backendErrorExplanation, backendGetJson } from "./lib/core/api.js";
import {
	markAppBootStart,
	initPageDiagnostics,
	markPageDiagnostics,
	markFrontendTimingOnce,
	measureFrontendTiming,
	observeFirstContentPaint
} from "./lib/core/diagnostics.js";
import { AVAILABLE_LOCALES } from "./lib/core/available-locales.js";
import {
	appLocale,
	applyLocaleAttrs,
	DEFAULT_LOCALE,
	isPseudoLocale,
	setLocale,
	setMessages,
	t,
	tData,
	tWithElements
} from "./lib/core/i18n.js";
import { dismissSiteNotice, setAuthRender, signedIn } from "./lib/core/session.js";
import { initServerSync, officialWrite, officialWriteAvailable } from "./lib/core/serversync.js";
import { initTheme, setThemeChoice } from "./lib/core/theme.js";
import { listToolToggle, toggleFav } from "./lib/core/store.js";
import { navigateTo, normalizeLegacyHashRoute } from "./lib/core/routing.js";
import { icon } from "./lib/atoms/icon.js";
import { syncFavButtons } from "./lib/molecules/favbtn.js";
import { initLazyHealthPopovers } from "./lib/molecules/health-popover-lazy.js";
import { closeAcctMenu, renderAccount, syncSubmitButton, toggleAcctMenu } from "./lib/organisms/account.js";
import { initIconFallbacks } from "./lib/organisms/icon-fallbacks.js";
import { clearIssueContext, initIssueDrawer, syncIssueReportTrigger } from "./lib/organisms/issue-drawer.js";
import { closeWhatsNew, initWhatsNew, renderWhatsNew } from "./lib/organisms/whats-new.js";
import { closeLangMenu, renderLangPicker, showLangNote, toggleLangMenu } from "./lib/organisms/langpicker.js";
import { render } from "./views/router.js";

/* Tell the boot watchdog in index.html that the module graph resolved. This
   module's body only runs once every static import it depends on has loaded,
   so reaching this line is exactly the condition the watchdog is waiting for —
   a failed module request would have left the page blank instead. */
document.documentElement.setAttribute("data-booted", "1");
markAppBootStart();
initPageDiagnostics();
const observedFirstContentPaint = observeFirstContentPaint();
const bootLocale = appLocale();

function activateDeferredStyles() {
	for (const preload of document.querySelectorAll('link[data-deferred-style][rel="preload"]')) {
		if (!(preload instanceof HTMLLinkElement) || preload.dataset.loaded === "1") continue;
		preload.dataset.loaded = "1";
		const stylesheet = document.createElement("link");
		stylesheet.rel = "stylesheet";
		stylesheet.href = preload.href;
		document.head.append(stylesheet);
	}
}
activateDeferredStyles();

/** @type {Promise<typeof import("./lib/organisms/quickview.js")> | null} */
let quickViewModule = null;
function loadQuickView() {
	quickViewModule ||= import("./lib/organisms/quickview.js");
	return quickViewModule;
}
function closeQuickViewIfLoaded() {
	const qv = $("#qv");
	if (!qv || qv.classList.contains("hidden")) return;
	loadQuickView()
		.then((m) => m.closeQuickView())
		.catch(() => undefined);
}
/** @param {KeyboardEvent} e */
function trapQuickViewIfLoaded(e) {
	if (!quickViewModule) return;
	quickViewModule.then((m) => m.qvTrap(e)).catch(() => undefined);
}
/** @param {string} name */
function openQuickViewFor(name) {
	loadQuickView()
		.then((m) => m.openQuickView(name))
		.catch(() => undefined);
}
/** @param {() => void} task */
function afterFirstPaint(task) {
	const run = () => {
		setTimeout(task, 0);
	};
	if (typeof window.requestAnimationFrame === "function") {
		window.requestAnimationFrame(run);
	} else {
		run();
	}
}

/** @type {Promise<typeof import("./lib/organisms/command-palette.js")> | null} */
let commandPaletteModule = null;
function loadCommandPalette() {
	commandPaletteModule ||= import("./lib/organisms/command-palette.js").catch((error) => {
		commandPaletteModule = null;
		throw error;
	});
	return commandPaletteModule;
}
function syncCommandPaletteIfLoaded() {
	if (!commandPaletteModule) return;
	commandPaletteModule.then((m) => m.syncCommandPaletteChrome()).catch(() => undefined);
}

const SHELL_I18N_ATTRS = [
	["aria-label", "data-i18n-aria-label"],
	["placeholder", "data-i18n-placeholder"],
	["title", "data-i18n-title"]
];

/** @param {string} selector @param {string} html */
function setShellHtml(selector, html) {
	const node = $(selector);
	if (node) node.innerHTML = html;
}

function localizeShell() {
	for (const node of document.querySelectorAll("[data-i18n]")) {
		const key = node.getAttribute("data-i18n") || "";
		node.textContent = tData(key, node.getAttribute("data-i18n-fallback") || node.textContent?.trim() || "");
	}
	for (const [target, keyAttr] of SHELL_I18N_ATTRS) {
		for (const node of document.querySelectorAll(`[${keyAttr}]`)) {
			const key = node.getAttribute(keyAttr) || "";
			node.setAttribute(target, tData(key, node.getAttribute(target) || ""));
		}
	}
	setShellHtml(
		".footer__legal",
		tWithElements(
			"shell.footer.legal",
			"Catalog content under $1 · $2",
			{
				html: '<a href="https://creativecommons.org/publicdomain/zero/1.0/" target="_blank" rel="noopener nofollow">CC0</a>'
			},
			{
				html: '<a href="https://github.com/schiste/toolhub-evolved" target="_blank" rel="noopener nofollow">Toolhub Evolved v0.2.0</a>'
			}
		)
	);
	syncCommandPaletteIfLoaded();
}

let lastKnownSignedIn = signedIn();
function routeNeedsAuthResolution(path = window.location.pathname) {
	if (path === "/login" || path === "/user/login" || path === "/account" || path === "/add-or-remove-tools") {
		return true;
	}
	if (
		path === "/my-lists" ||
		path === "/favorites" ||
		path === "/preferences" ||
		path === "/my-tools" ||
		path === "/developer-settings"
	) {
		return true;
	}
	if (path === "/lists/create") return true;
	if (path.startsWith("/lists/") && path.endsWith("/edit")) return true;
	if (path.startsWith("/tools/") && (path.endsWith("/edit") || path.endsWith("/edit-annotations"))) return true;
	return false;
}

setAuthRender(() => {
	const wasSignedIn = lastKnownSignedIn;
	const isSignedInNow = signedIn();
	lastKnownSignedIn = isSignedInNow;
	renderAccount();
	syncIssueReportTrigger();
	syncSubmitButton();
	if (wasSignedIn !== isSignedInNow || routeNeedsAuthResolution()) runRender();
});
applyLocaleAttrs();
if (bootLocale === DEFAULT_LOCALE || isPseudoLocale(bootLocale)) {
	markFrontendTimingOnce("labels-loaded", { locale: bootLocale, source: "fallback" });
}

/** @param {string} name */
function toggleFavorite(name) {
	const on = toggleFav(name);
	syncFavButtons(name, on);
	if (officialWriteAvailable()) {
		const path = on ? "/v1/write/user/favorites/" : `/v1/write/user/favorites/${encodeURIComponent(name)}/`;
		officialWrite(on ? "POST" : "DELETE", path, on ? { name } : undefined).catch((error) => {
			// Keep the local overlay responsive, but explain that official sync failed.
			showApiToast(
				t(
					"favorites.syncFailed",
					"Favorite saved locally, but official Toolhub sync failed: $1",
					backendErrorExplanation(error)
				),
				"warning"
			);
			hideApiToastSoon(6000);
		});
	}
}
const siteNotice = document.querySelector("[data-sitenotice]");
const siteNoticeDismiss = document.querySelector("[data-dismiss-sitenotice]");
if (siteNoticeDismiss) {
	siteNoticeDismiss.addEventListener("click", () => {
		try {
			dismissSiteNotice();
		} catch {}
		document.documentElement.classList.add("sitenotice-dismissed");
		siteNotice?.setAttribute("hidden", "");
	});
}

/* Color theme: Light/Dark toggle. The active option reflects the RESOLVED theme
   (<html data-theme>), so it shows the right state even before an explicit choice
   is made (System is the implicit default only while nothing is stored). */
initTheme();
initIconFallbacks();
initIssueDrawer();
// Cards ship without the score popover's breakdown; fill it in once each route
// is on screen and the page is idle.
initLazyHealthPopovers();
afterFirstPaint(() => {
	initWhatsNew().catch(() => undefined);
});
// "System" is a default picker, not a toggle option: it is the implicit default used
// while nothing is stored in localStorage (theme.js then follows the OS preference).
// The toggle therefore exposes only Light and Dark.
function themeOptions() {
	return [
		["light", t("theme.light", "Light theme"), "sun"],
		["dark", t("theme.dark", "Dark theme"), "moon"]
	];
}
const themeToggle = $("#theme-toggle");

function renderThemeToggle() {
	if (!themeToggle) return;
	const active = document.documentElement.getAttribute("data-theme");
	for (const [value, label, iconName] of themeOptions()) {
		const checked = value === active;
		const option = themeToggle.querySelector(`[data-theme-choice="${value}"]`) ?? document.createElement("button");
		option.setAttribute("type", "button");
		option.className = `theme-toggle__opt${checked ? " is-active" : ""}`;
		option.setAttribute("role", "radio");
		option.setAttribute("aria-checked", String(checked));
		option.setAttribute("data-theme-choice", value);
		option.setAttribute("title", label);
		option.setAttribute("aria-label", label);
		option.setAttribute("tabindex", checked ? "0" : "-1");
		if (!option.parentElement) {
			option.innerHTML = icon(iconName);
			themeToggle.append(option);
		}
	}
}
renderThemeToggle();
localizeShell();
if (themeToggle) {
	themeToggle.addEventListener("click", (e) => {
		const btn = e.target?.closest("[data-theme-choice]");
		if (!btn) return;
		setThemeChoice(/** @type {string} */ (btn.getAttribute("data-theme-choice")));
		renderThemeToggle();
	});
	themeToggle.addEventListener("keydown", (e) => {
		if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) return;
		const option = e.target?.closest("[data-theme-choice]");
		// In this two-choice group, every arrow wraps to the other radio.
		const other = option?.nextElementSibling || option?.previousElementSibling;
		if (!(other instanceof HTMLButtonElement)) return;
		e.preventDefault();
		other.focus();
		other.click();
	});
}
// While no explicit choice is stored, keep the active highlight in sync with the OS.
if (window.matchMedia) window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", renderThemeToggle);

/* Public API cache refresh toast: stale cached Toolhub data can render first,
   then these events tell users the live refresh is happening in the background. */
const refreshingApiUrls = new Set();
/** @type {ReturnType<typeof setTimeout> | null} */
let apiToastTimer = null;
/** @type {ReturnType<typeof setTimeout> | null} */
let apiRefreshRenderTimer = null;
let pendingApiRefreshRender = false;
let rendersInFlight = 0;
function toastRegion() {
	let region = $("#toast-region");
	if (region) return region;
	region = document.createElement("div");
	region.id = "toast-region";
	region.className = "toast-region";
	region.setAttribute("aria-live", "polite");
	region.setAttribute("aria-atomic", "true");
	document.body.append(region);
	return region;
}
/** @param {string} message @param {string} [variant] */
function showApiToast(message, variant = "") {
	const region = toastRegion();
	const cls = variant ? ` toast--${variant}` : "";
	const toast = document.createElement("div");
	toast.className = `toast${cls}`;
	toast.setAttribute("role", "status");
	toast.textContent = message;
	region.replaceChildren(toast);
	if (apiToastTimer) clearTimeout(apiToastTimer);
}
/** @param {number} [ms] */
function hideApiToastSoon(ms = 2400) {
	if (apiToastTimer) clearTimeout(apiToastTimer);
	apiToastTimer = setTimeout(() => {
		const region = $("#toast-region");
		if (region) region.innerHTML = "";
	}, ms);
}
/* A data-refresh event repaints the route by re-running render(), which
   re-issues everything that route fetches — and those fetches can emit refresh
   events of their own. That is a feedback loop with nothing damping it: one
   such loop re-requested /v1/me/tools/ about 1.5 times a second until the
   webservice had no worker left for anything else.

   The emitters are meant to be self-limiting (they only fire when data actually
   changed), but that is a property every future emitter has to preserve, and it
   is not checkable from here. So bound it: a refresh repaint is cosmetic — the
   route already rendered with real data — and dropping some costs nothing.
   Navigating resets the budget, because that is a fresh route with fresh work. */
const MAX_REFRESH_RENDERS_PER_ROUTE = 4;
let refreshRendersThisRoute = 0;
export function resetRefreshRenderBudget() {
	refreshRendersThisRoute = 0;
	pendingApiRefreshRender = false;
	if (apiRefreshRenderTimer) clearTimeout(apiRefreshRenderTimer);
	apiRefreshRenderTimer = null;
}
function scheduleApiRefreshRender() {
	if (rendersInFlight > 0) {
		pendingApiRefreshRender = true;
		return;
	}
	if (refreshRendersThisRoute >= MAX_REFRESH_RENDERS_PER_ROUTE) return;
	if (apiRefreshRenderTimer) clearTimeout(apiRefreshRenderTimer);
	apiRefreshRenderTimer = setTimeout(() => {
		apiRefreshRenderTimer = null;
		if (refreshRendersThisRoute >= MAX_REFRESH_RENDERS_PER_ROUTE) return;
		refreshRendersThisRoute += 1;
		runRender();
	}, 150);
}

/** Start a tracked render and release at most one coalesced refresh afterwards. */
function runRender() {
	rendersInFlight += 1;
	const task = Promise.resolve(render());
	task.then(finishRender, finishRender);
	return task;
}

function finishRender() {
	rendersInFlight = Math.max(0, rendersInFlight - 1);
	if (rendersInFlight > 0 || !pendingApiRefreshRender) return;
	pendingApiRefreshRender = false;
	scheduleApiRefreshRender();
}
document.addEventListener("toolhub:api-cache-refresh", (e) => {
	const detail = /** @type {{ url?: string, state?: string }} */ (/** @type {CustomEvent} */ (e).detail || {});
	const url = String(detail.url || "");
	if (detail.state === "start") {
		if (url) refreshingApiUrls.add(url);
		showApiToast(t("api.refreshingLiveData", "Checking the local catalog…"));
		return;
	}
	if (detail.state === "server-background") {
		if (url) refreshingApiUrls.delete(url);
		showApiToast(t("api.refreshingLiveData", "Checking the local catalog…"));
		hideApiToastSoon(1800);
		return;
	}
	if (url) refreshingApiUrls.delete(url);
	if (refreshingApiUrls.size > 0) return;
	if (detail.state === "success") {
		showApiToast(t("api.liveDataUpdated", "Local catalog data updated."), "success");
		scheduleApiRefreshRender();
		hideApiToastSoon();
	} else if (detail.state === "error") {
		showApiToast(t("api.refreshFailed", "Showing saved Toolhub data; refresh failed."), "warning");
		hideApiToastSoon(3600);
	}
});
document.addEventListener("toolhub:evolved-summaries-refresh", () => {
	scheduleApiRefreshRender();
});
document.addEventListener("toolhub:endorsements-refresh", () => {
	scheduleApiRefreshRender();
});

/* Skip link focuses the view without hijacking the route. */
const skip = $(".skip");
if (skip) {
	skip.addEventListener("click", (e) => {
		e.preventDefault();
		const m = $("#view");
		m?.focus();
		m?.scrollIntoView();
	});
}

/* Card controls route normally; the remaining card surface opens the quick view. */
$("#view")?.addEventListener("click", (e) => {
	const fav = e.target?.closest("[data-fav]");
	if (fav) {
		e.preventDefault();
		e.stopPropagation();
		toggleFavorite(/** @type {string} */ (fav.getAttribute("data-fav")));
		return;
	}
	const add = e.target?.closest("[data-listadd]");
	if (add) {
		e.preventDefault();
		const on = listToolToggle(
			/** @type {string} */ (add.getAttribute("data-listadd")),
			/** @type {string} */ (add.getAttribute("data-tn"))
		);
		add.classList.toggle("is-on", on);
		add.setAttribute("aria-pressed", String(on));
		const m = add.querySelector(".savemenu__mark");
		if (m) m.innerHTML = on ? icon("check") : icon("add");
		return;
	}
	const q = e.target?.closest("[data-q]");
	if (q && !q.matches("a[href]")) {
		e.preventDefault();
		navigateTo(`/search?q=${encodeURIComponent(/** @type {string} */ (q.getAttribute("data-q")))}`);
		return;
	}
	if (e.target?.closest(".health-popover")) return;
	if (e.target?.closest("a[href]")) return; // real links route natively
	const card = e.target?.closest("[data-tool]");
	if (card) {
		openQuickViewFor(/** @type {string} */ (card.getAttribute("data-tool")));
	} // default: peek
});
// Keyboard: Enter/Space on a focused tool card opens the quick-view.
$("#view")?.addEventListener("keydown", (e) => {
	if (e.key !== "Enter" && e.key !== " ") return;
	if (e.target?.closest(".health-popover")) return;
	const card = e.target?.closest("[data-tool]");
	if (card && e.target === card) {
		e.preventDefault();
		openQuickViewFor(/** @type {string} */ (card.getAttribute("data-tool")));
	}
});

/* Quick-view modal: backdrop/close, Esc + Tab-trap */
$("#qv")?.addEventListener("click", (e) => {
	const fav = e.target?.closest("[data-fav]");
	if (fav) {
		e.preventDefault();
		toggleFavorite(/** @type {string} */ (fav.getAttribute("data-fav")));
		return;
	}
	if (e.target?.id === "qv" || e.target?.closest("[data-qv-close]")) {
		e.preventDefault();
		closeQuickViewIfLoaded();
	}
});
document.addEventListener("toolhub:route-render-start", () => {
	markPageDiagnostics(`${location.pathname}${location.search}`);
});
document.addEventListener("toolhub:navigation-start", () => {
	clearIssueContext();
	closeAcctMenu();
	closeWhatsNew();
	closeQuickViewIfLoaded();
});
document.addEventListener("keydown", (e) => {
	if (e.key === "Escape") {
		closeQuickViewIfLoaded();
		closeAcctMenu();
		closeLangMenu();
	} else {
		trapQuickViewIfLoaded(e);
	}
});

/* Account dropdown: toggle and close on outside click */
const accountEl = document.querySelector("#account");
if (accountEl) {
	accountEl.addEventListener("click", (e) => {
		if (e.target?.closest("#acct-btn")) {
			e.preventDefault();
			toggleAcctMenu();
			return;
		}
		if (e.target?.closest("#acct-menu a, #acct-menu button")) {
			closeAcctMenu();
		} // links route natively
	});
}
document.addEventListener("click", (e) => {
	if (!e.target?.closest("#account")) closeAcctMenu();
});
renderAccount();
syncSubmitButton();
// The command palette is an enhancement, not a prerequisite for routing. A
// transient failure of this chunk must never prevent the rest of the app from
// rendering; a later document load can fetch it again.
afterFirstPaint(() => {
	loadCommandPalette()
		.then((m) => {
			m.initCommandPalette({ beforeOpen: closeQuickViewIfLoaded });
			m.syncCommandPaletteChrome();
		})
		.catch(() => undefined);
});

/* Language picker: open/close the dropdown; picking an available language
   reloads into it, while future translatewiki languages show a not-yet note. */
renderLangPicker();
const langEl = document.querySelector("#langpicker");
if (langEl) {
	langEl.addEventListener("click", (e) => {
		if (e.target?.closest("#lang-btn")) {
			e.preventDefault();
			toggleLangMenu();
			return;
		}
		const opt = e.target?.closest("[data-lang]");
		if (opt) {
			e.preventDefault();
			const code = opt.getAttribute("data-lang") || "";
			if (AVAILABLE_LOCALES.includes(code)) {
				// A shipped catalog: persist the choice and reload so every
				// Intl formatter and lang/dir attribute rebinds to it.
				setLocale(code);
				location.reload();
			} else {
				showLangNote(opt.getAttribute("data-lang-name"));
			}
		}
	});
}
document.addEventListener("click", (e) => {
	if (!e.target?.closest("#langpicker")) closeLangMenu();
});

/* Clean SPA links use the History API; direct loads are handled by the Flask fallback. */
document.addEventListener("click", (e) => {
	if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
	const a = /** @type {HTMLAnchorElement | null} */ (e.target?.closest("a[href]"));
	if (!a) return;
	const href = a.getAttribute("href");
	if (!href || href.startsWith("#") || a.target || a.hasAttribute("download")) return;
	const url = new URL(href, location.href);
	// API and OAuth paths are handled by the webservice.
	const serverRoute = ["/api/", "/v1/", "/oauth/"].some((prefix) => url.pathname.startsWith(prefix));
	if (url.origin !== location.origin || serverRoute) return;
	e.preventDefault();
	navigateTo(url.pathname + url.search);
});
// Real navigation only — a refresh repaint calls render() directly and must not
// top its own budget back up, which would defeat the cap.
const renderForNavigation = () => {
	document.dispatchEvent(new Event("toolhub:navigation-start"));
	resetRefreshRenderBudget();
	runRender();
};
window.addEventListener("popstate", renderForNavigation);
window.addEventListener("toolhub:navigate", renderForNavigation);
normalizeLegacyHashRoute();
runRender().finally(() => {
	if (!observedFirstContentPaint) {
		markFrontendTimingOnce("first-content-paint", { source: "route-render-fallback" });
	}
	measureFrontendTiming("app-boot", { path: location.pathname });
});
// Non-English locale: fetch its catalog, install it, repaint the chrome.
// (English needs no fetch — the t() fallbacks ARE the English catalog.)
if (bootLocale !== DEFAULT_LOCALE && !isPseudoLocale(bootLocale)) {
	afterFirstPaint(() => {
		backendGetJson(`/i18n/${encodeURIComponent(bootLocale)}.json`)
			.then((catalog) => {
				if (catalog) {
					setMessages(catalog);
					markFrontendTimingOnce("labels-loaded", { locale: bootLocale, source: "catalog" });
					renderThemeToggle();
					localizeShell();
					renderWhatsNew();
					renderAccount();
					syncSubmitButton();
					runRender();
				} else {
					markFrontendTimingOnce("labels-loaded", {
						locale: DEFAULT_LOCALE,
						requestedLocale: bootLocale,
						source: "fallback-unavailable"
					});
				}
				return undefined;
			})
			.catch(() => {
				markFrontendTimingOnce("labels-loaded", {
					locale: DEFAULT_LOCALE,
					requestedLocale: bootLocale,
					source: "fallback-after-error"
				});
			});
	});
}
// Production sync: with a real Toolhub session the server overlay replaces
// the browser-local one and mutations write through (lib/core/serversync.js).
// Kicked off after first paint; a re-render follows via the auth-render hook.
afterFirstPaint(() => {
	initServerSync().catch(() => false);
});
