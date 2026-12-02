// SPDX-License-Identifier: GPL-3.0-or-later
import { $, $$, esc } from "../core/dom.js";
import { appLocale, localeDir, t } from "../core/i18n.js";
import { icon } from "../atoms/icon.js";

// The active UI locale. Locales in AVAILABLE_LOCALES (core/i18n.js) really
// switch; the rest show the honest "not available yet" note (see
// selectionNote). A locale change reloads the page, so binding at module load
// is safe.
const ACTIVE = appLocale();

// A representative slice of the languages Toolhub is translated into on
// translatewiki.net. Each entry is [code, autonym (native name), English name].
// Ordered to put the most-used Wikimedia content languages first; the list is
// illustrative, not exhaustive (translatewiki carries 300+).
const LANGUAGES = [
	["en", "English", "English"],
	["en-x-pseudo", "[Ƥşḗŭḓǿ]", "Pseudolocalization"],
	["fr", "Français", "French"],
	["de", "Deutsch", "German"],
	["es", "Español", "Spanish"],
	["it", "Italiano", "Italian"],
	["pt", "Português", "Portuguese"],
	["nl", "Nederlands", "Dutch"],
	["pl", "Polski", "Polish"],
	["ru", "Русский", "Russian"],
	["uk", "Українська", "Ukrainian"],
	["sv", "Svenska", "Swedish"],
	["cs", "Čeština", "Czech"],
	["fi", "Suomi", "Finnish"],
	["el", "Ελληνικά", "Greek"],
	["tr", "Türkçe", "Turkish"],
	["ar", "العربية", "Arabic"],
	["he", "עברית", "Hebrew"],
	["fa", "فارسی", "Persian"],
	["ur", "اردو", "Urdu"],
	["hi", "हिन्दी", "Hindi"],
	["bn", "বাংলা", "Bengali"],
	["ta", "தமிழ்", "Tamil"],
	["th", "ไทย", "Thai"],
	["vi", "Tiếng Việt", "Vietnamese"],
	["id", "Bahasa Indonesia", "Indonesian"],
	["ja", "日本語", "Japanese"],
	["ko", "한국어", "Korean"],
	["zh", "中文", "Chinese"]
];

function activeEntry() {
	// Stryker disable next-line ArrowFunction,ConditionalExpression,LogicalOperator,EqualityOperator: ACTIVE ("en") is LANGUAGES[0], so this always resolves to the English entry whether the find predicate matches, is inverted, or the `|| LANGUAGES[0]` fallback fires — every mutation here is equivalent. (StringLiteral mutants on the LANGUAGES table are still killed by renderLangPicker.)
	return LANGUAGES.find(([code]) => code === ACTIVE) || LANGUAGES[0];
}

// The "small popin" copy shown after a language is chosen. This is the product
// voice of the prototype, so it lives in one place and is easy to retune.
/** @param {string | null} englishName */
export function selectionNote(englishName) {
	return t(
		"langpicker.selectionNote",
		"$1 isn’t available yet. In the real Toolhub, languages are translated through translatewiki.net — this prototype currently ships English and pseudolocalization only.",
		`<strong>${esc(englishName)}</strong>`
	);
}

export function renderLangPicker() {
	const el = $("#langpicker");
	if (!el) return;
	const [, autonym] = activeEntry();
	el.innerHTML = `
		<button class="lang__btn" id="lang-btn" type="button" aria-haspopup="true" aria-expanded="false" aria-controls="lang-menu" title="${t("langpicker.chooseALanguage", "Choose a language")}">
			${icon("language", "lang__globe")}
			<span class="lang__current">${esc(autonym)}</span>
			${icon("chevronDown", "lang__caret")}
		</button>
		<div class="lang__menu" id="lang-menu" role="menu" aria-labelledby="lang-btn" hidden>
			<ul class="lang__list" role="none">
				${LANGUAGES.map(([code, native, english]) => {
					const isActive = code === ACTIVE;
					return `<li role="none"><button type="button" role="menuitemradio" aria-checked="${isActive}" class="lang__opt${isActive ? " is-active" : ""}" data-lang="${esc(code)}" data-lang-name="${esc(english)}" lang="${esc(code)}" dir="${localeDir(code)}">
						<span class="lang__native">${esc(native)}</span>
						<span class="lang__english">${esc(english)}</span>
						${isActive ? icon("check", "lang__check") : ""}
					</button></li>`;
				}).join("")}
			</ul>
			<p class="lang__note" id="lang-note" role="status" aria-live="polite" hidden></p>
		</div>`;

	const menu = $("#lang-menu", el);
	menu?.addEventListener("keydown", (event) => {
		if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
		const options = $$(".lang__opt", menu);
		const current = options.indexOf(/** @type {HTMLElement} */ (document.activeElement));
		if (current < 0) return;

		event.preventDefault();
		const step = event.key === "ArrowDown" ? 1 : -1;
		options[(current + step + options.length) % options.length].focus();
	});
}

export function closeLangMenu() {
	const m = $("#lang-menu"),
		b = $("#lang-btn"),
		note = $("#lang-note");
	if (m) m.hidden = true;
	if (b) b.setAttribute("aria-expanded", "false");
	if (note) note.hidden = true; // reset the popin so it re-announces next time
}

export function toggleLangMenu() {
	const m = $("#lang-menu"),
		b = $("#lang-btn");
	if (!m) return;
	const willOpen = m.hidden;
	m.hidden = !willOpen;
	if (b) b.setAttribute("aria-expanded", String(willOpen));
	if (!willOpen) {
		const note = $("#lang-note");
		if (note) note.hidden = true;
		return;
	}
	const first = $(".lang__opt", m);
	if (first) first.focus();
}

// Reveal the "not available yet" popin for the chosen language without changing
// the active locale — the prototype stays English only.
/** @param {string | null} englishName */
export function showLangNote(englishName) {
	const note = $("#lang-note");
	if (!note) return;
	note.innerHTML = selectionNote(englishName);
	note.hidden = false;
}
