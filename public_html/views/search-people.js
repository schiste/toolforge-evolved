// SPDX-License-Identifier: GPL-3.0-or-later
import { dirAttrs, esc } from "../lib/core/dom.js";
import { fmt, t } from "../lib/core/i18n.js";
import { searchCommunity } from "../lib/core/people.js";
import { personHref } from "../lib/core/routing.js";

const PEOPLE_PREVIEW_SIZE = 4;

/** @param {string} query */
export async function searchPeoplePreview(query) {
	const q = query.trim().slice(0, 255);
	if (!q) return "";

	const directoryHref = `/people?${new URLSearchParams({ q })}`;
	const directory = await searchCommunity({ q, pageSize: PEOPLE_PREVIEW_SIZE }).catch(() => null);
	const title = t("commandPalette.people", "People");
	const count = directory?.count || 0;
	const summary = count > 0 ? t("authors.communityCount", "$1 results", fmt(count)) : "";
	let body = `<p class="muted" role="status">${esc(t("search.peopleUnavailable", "People search is unavailable."))}</p>`;
	if (directory) {
		const profiles = directory.primaryResults
			.map((/** @type {any} */ item) => {
				if (item?.kind === "person" && item.person?.id && item.person.displayName) {
					const name = item.person.displayName;
					return `<li><a href="${esc(personHref(item.person))}"${dirAttrs(name)}>${esc(name)}</a></li>`;
				}
				if (item?.kind === "account" && item.account?.id && item.account.username) {
					const name = item.account.username;
					const href = `/people?${new URLSearchParams({ q, account: String(item.account.id) })}`;
					const kind = t("authors.accountResult", "Official account");
					return `<li><a href="${esc(href)}"${dirAttrs(name)}>${esc(name)}</a> <span class="muted">${esc(kind)}</span></li>`;
				}
				return "";
			})
			.filter(Boolean)
			.slice(0, PEOPLE_PREVIEW_SIZE);
		body =
			profiles.length > 0
				? `<ul class="search-people__list">${profiles.join("")}</ul>`
				: `<p class="empty">${esc(t("search.noPeople", "No people or accounts match this search."))}</p>`;
	}
	return `<section class="search-people" aria-labelledby="search-people-title">
		<div class="section-head">
			<h2 id="search-people-title">${esc(title)}</h2>
			${summary ? `<span class="muted">${esc(summary)}</span>` : ""}
		</div>
		${body}
		<a href="${esc(directoryHref)}">${esc(t("search.openPeopleDirectory", "Search the community directory"))}</a>
	</section>`;
}
