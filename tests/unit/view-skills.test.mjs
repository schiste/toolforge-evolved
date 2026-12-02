// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test, vi } from "vitest";
import { backendGetJson } from "../../public_html/lib/core/api.js";
import { viewSkillsCatalog } from "../../public_html/views/skills.js";

vi.mock("../../public_html/lib/core/api.js", async (original) => ({ ...(await original()), backendGetJson: vi.fn() }));

test("skill details link the entrypoint and license supplied with the reviewed manifest", async () => {
	const uri = "skill://provider/example/SKILL.md";
	const record = {
		name: "example",
		description: "Search the wiki",
		tool_names: [],
		evolved: {
			source: { repository: "https://github.com/example/wiki-skills" },
			mcp: { resource_uri: uri },
			skill: {
				root: "skills/example",
				entrypoint: "SKILL.md",
				frontmatter: { license: "MIT" },
				resources: [{ uri }]
			}
		}
	};
	const attribution = {
		author: [{ name: "Example <author>" }],
		source: "https://github.com/example/wiki-skills/blob/rev/skills/example/SKILL.md",
		licenseUrl: "https://github.com/example/wiki-skills/blob/rev/LICENSE"
	};
	record.evolved.skill.resources[0]._meta = { "org.toolforge.toolhub-evolved/attribution": attribution };
	backendGetJson.mockResolvedValue(record);
	const params = new URLSearchParams({ artifact_id: "skill:example" });
	const { html } = await viewSkillsCatalog(params);
	assert.ok(html.includes(`href="${attribution.source}">SKILL.md</a>`));
	assert.ok(html.includes(`href="${attribution.licenseUrl}">MIT</a>`));
	assert.ok(html.includes("Example &lt;author&gt;"));
	attribution.source = "javascript:alert(1)";
	delete attribution.licenseUrl;
	const fallback = await viewSkillsCatalog(params);
	assert.ok(!fallback.html.includes("javascript:"));
	assert.ok(fallback.html.includes("<dd>MIT</dd>"));
});
