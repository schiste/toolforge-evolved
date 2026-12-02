// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { beforeEach, test, vi } from "vitest";
import { searchPeoplePreview } from "../../public_html/views/search-people.js";

const { backendGetJson } = vi.hoisted(() => ({ backendGetJson: vi.fn() }));
vi.mock("../../public_html/lib/core/api.js", async (importOriginal) => ({
	...(await importOriginal()),
	backendGetJson
}));

beforeEach(() => backendGetJson.mockReset());

test("people preview displays only up to four public people or accounts with a query-preserving directory link", async () => {
	backendGetJson.mockResolvedValue({
		count: 9,
		primaryResults: [
			{ kind: "person", person: { id: "p1", slug: "ada/lovelace", displayName: "Ada <script>" } },
			{ kind: "account", account: { id: "123/4", username: "Grace & company" } },
			{ kind: "person", person: { id: "p3", displayName: "Jo" } },
			{ kind: "person", person: { id: "p4", displayName: "Sam" } },
			{ kind: "person", person: { id: "p5", displayName: "Unshown profile" } }
		],
		relatedTools: { count: 1, results: [{ title: "Related tool" }] },
		unresolvedEvidence: { count: 1, results: [{ label: "Unresolved attribution" }] }
	});
	const html = await searchPeoplePreview("  Ada & friends  ");
	const url = "/v1/community/?q=Ada+%26+friends&page_size=4";
	assert.deepEqual(backendGetJson.mock.calls, [[url]]);
	assert.match(html, /9 results/);
	assert.match(html, /href="\/people\/ada%2Flovelace"/);
	assert.match(html, /Ada &lt;script&gt;/);
	assert.match(html, /href="\/people\?q=Ada\+%26\+friends&amp;account=123%2F4"/);
	assert.match(html, /Grace &amp; company/);
	assert.match(html, /href="\/people\?q=Ada\+%26\+friends"/);
	assert.equal((html.match(/<li>/g) || []).length, 4);
	assert.doesNotMatch(html, /Unshown profile|Related tool|Unresolved attribution|<script>/i);
});

test("people preview skips blank queries and distinguishes no matches from an unavailable directory", async () => {
	assert.equal(await searchPeoplePreview("  "), "");
	assert.equal(backendGetJson.mock.calls.length, 0);
	backendGetJson.mockResolvedValueOnce({ count: 0, results: [] }).mockResolvedValueOnce(null);
	assert.match(await searchPeoplePreview("Nobody"), /No people or accounts match this search/);
	assert.match(await searchPeoplePreview("Ada"), /People search is unavailable/);
});
