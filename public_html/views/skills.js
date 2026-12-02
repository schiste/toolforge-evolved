// SPDX-License-Identifier: GPL-3.0-or-later
import { backendGetJson } from "../lib/core/api.js";
import { esc, safeHttpUrl } from "../lib/core/dom.js";
import { fmt, t } from "../lib/core/i18n.js";
import { toolHref } from "../lib/core/routing.js";

const ARTIFACTS_PATH = "/v1/catalog/artifacts/";

/** @param {{ q?: string, page?: number, id?: string }} options */
export function skillsCatalogHref({ q = "", page = 1, id = "" } = {}) {
	const params = new URLSearchParams({ artifact_type: "skill" });
	if (q) params.set("q", q);
	if (page > 1) params.set("page", String(page));
	if (id) params.set("artifact_id", id);
	return `/search?${params}`;
}

/** @param {CatalogSkillArtifact} skill @param {string} q */
function artifactCard(skill, q) {
	const href = skillsCatalogHref({ id: skill.evolved.artifact_id, q });
	return `<li class="panel"><h2 class="panel__title"><a href="${esc(href)}" dir="auto">${esc(skill.name)}</a></h2>
		<p dir="auto">${esc(skill.description)}</p></li>`;
}

/** @param {string} id @param {string} q */
async function viewSkill(id, q) {
	const skill = /** @type {CatalogSkillArtifact | null} */ (
		await backendGetJson(`${ARTIFACTS_PATH}${encodeURIComponent(id)}/`)
	);
	const back = `<p><a href="${esc(skillsCatalogHref({ q }))}">${t("search.browseSkills", "Browse skills")}</a></p>`;
	if (!skill) {
		const title = t("skills.unavailable", "Skill snapshot unavailable");
		return { title, html: `<div class="container page"><h1 class="page__title">${title}</h1>${back}</div>` };
	}
	const snapshot = skill.evolved;
	const sourceUrl = safeHttpUrl(snapshot.source.repository);
	const resources = snapshot.skill.resources.map((resource) => `<li><code>${esc(resource.uri)}</code></li>`).join("");
	const linked = skill.tool_names
		.map((name) => `<li><a href="${esc(toolHref(name))}">${esc(name)}</a></li>`)
		.join("");
	const { license, compatibility } = snapshot.skill.frontmatter;
	const entry = snapshot.skill.resources.find((resource) => resource.uri === snapshot.mcp.resource_uri);
	const attribution = entry?._meta?.["org.toolforge.toolhub-evolved/attribution"];
	const entryUrl = safeHttpUrl(attribution?.source);
	const licenseUrl = safeHttpUrl(attribution?.licenseUrl);
	const authors = Array.isArray(attribution?.author)
		? attribution.author
				.map((author) => author?.name)
				.filter(Boolean)
				.join(", ")
		: "";
	return {
		title: skill.name,
		html: `<div class="container page">
			${back}<h1 class="page__title" dir="auto">${esc(skill.name)}</h1>
			<p dir="auto">${esc(skill.description)}</p>
			<div class="panel"><dl>
				<dt>${t("skills.source", "Source repository")}</dt><dd>${sourceUrl ? `<a href="${esc(sourceUrl)}">${esc(sourceUrl)}</a>` : esc(snapshot.source.id)}</dd>
				${authors ? `<dt>${t("toolCard.authors", "Authors")}</dt><dd dir="auto">${esc(authors)}</dd>` : ""}
				${entryUrl ? `<dt>${t("tool.skillEntrypoint", "Entrypoint")}</dt><dd><a href="${entryUrl}">${esc(snapshot.skill.entrypoint)}</a></dd>` : ""}
				<dt>${t("tool.skillRoot", "Skill root")}</dt><dd><code>${esc(snapshot.skill.root)}</code></dd>
				<dt>${t("skills.revision", "Source revision")}</dt><dd><code>${esc(snapshot.revision)}</code></dd>
				<dt>${t("skills.digest", "Snapshot SHA-256")}</dt><dd><code>${esc(snapshot.content_sha256)}</code></dd>
				${license ? `<dt>${t("skills.license", "License")}</dt><dd>${licenseUrl ? `<a href="${licenseUrl}">${esc(String(license))}</a>` : esc(String(license))}</dd>` : ""}
				${compatibility ? `<dt>${t("skills.compatibility", "Compatibility")}</dt><dd>${esc(String(compatibility))}</dd>` : ""}
				<dt>${t("tool.skillReviewStatus", "Review status")}</dt><dd>${t("skills.approved", "Approved")}</dd>
				<dt>${t("skills.mcpResource", "MCP resource")}</dt><dd><code>${esc(snapshot.mcp.resource_uri)}</code></dd>
			</dl></div>
			<h2>${t("tool.skillResources", "Resources")}</h2><ul>${resources}</ul>
			${linked ? `<h2>${t("tool.relatedTitle", "Related tools")}</h2><ul>${linked}</ul>` : ""}
		</div>`
	};
}

/** @param {URLSearchParams} params */
export async function viewSkillsCatalog(params) {
	const q = (params.get("q") || "").trim();
	const id = params.get("artifact_id");
	if (id) return viewSkill(id, q);
	const page = Math.max(1, Math.min(10000, Number.parseInt(params.get("page") || "1", 10) || 1));
	const query = new URLSearchParams({ artifact_type: "skill", q, page: String(page) });
	const data =
		/** @type {{ count: number, next: string | null, previous: string | null, results: CatalogSkillArtifact[] } | null} */ (
			await backendGetJson(`${ARTIFACTS_PATH}?${query}`)
		);
	if (!data) throw new Error(t("skills.catalogUnavailable", "Could not load the skills catalog."));
	const title = t("search.browseSkills", "Browse skills");
	const toolsHref = q ? `/search?q=${encodeURIComponent(q)}` : "/search";
	return {
		title,
		html: `<div class="container page">
			<h1 class="page__title">${title}</h1>
			<p><a href="${esc(toolsHref)}">${t("search.browseTools", "Browse tools")}</a></p>
			<form method="get" action="/search" role="search">
				<input type="hidden" name="artifact_type" value="skill">
				<label for="catalog-skill-q">${t("skills.search", "Search skills")}</label>
				<input id="catalog-skill-q" type="search" name="q" value="${esc(q)}">
				<button class="btn btn--primary btn--md" type="submit">${t("skills.search", "Search skills")}</button>
			</form>
			<p aria-live="polite">${t("skills.count", "$1 {{PLURAL:$2|skill|skills}}", fmt(data.count), data.count)}</p>
			${data.results.length > 0 ? `<ul class="card-grid grid-tools" role="list">${data.results.map((skill) => artifactCard(skill, q)).join("")}</ul>` : `<p class="empty">${t("skills.noMatches", "No skills match this search.")}</p>`}
			<nav class="pager" aria-label="${t("search.pagination", "Pagination")}">
				${data.previous ? `<a class="pager__btn" href="${esc(skillsCatalogHref({ q, page: page - 1 }))}">${t("pager.prev", "‹ Prev")}</a>` : ""}
				${data.next ? `<a class="pager__btn" href="${esc(skillsCatalogHref({ q, page: page + 1 }))}">${t("pager.next", "Next ›")}</a>` : ""}
			</nav>
		</div>`
	};
}
