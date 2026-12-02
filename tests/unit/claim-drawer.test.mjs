// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { beforeEach, test, vi } from "vitest";

const h = vi.hoisted(() => ({ backendGetJson: vi.fn(), serverWrite: vi.fn() }));

vi.mock("../../public_html/lib/core/api.js", async (importOriginal) => {
	const actual = await importOriginal();
	return { ...actual, backendGetJson: h.backendGetJson };
});
vi.mock("../../public_html/lib/core/serversync.js", async (importOriginal) => {
	const actual = await importOriginal();
	return { ...actual, serverWrite: h.serverWrite };
});

const { closeClaimDrawer, openClaimDrawer } = await import("../../public_html/lib/organisms/claim-drawer.js");
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

function options(claims = []) {
	return {
		claims,
		options: [
			{
				method: "author_display_name",
				relationship: "author",
				available: true,
				authorNames: ["Ada Lovelace"]
			}
		]
	};
}

beforeEach(() => {
	closeClaimDrawer();
	document.querySelector("[data-claim-drawer]")?.remove();
	document.body.className = "";
	vi.clearAllMocks();
});

test("claim drawer creates a listed-author association without internal relationship options", async () => {
	h.backendGetJson.mockResolvedValue(options());
	h.serverWrite.mockResolvedValue({ claims: [{ id: 1 }] });
	await openClaimDrawer("ada-tool");
	assert.ok(document.body.classList.contains("claim-drawer-open"));
	assert.ok(document.body.textContent.includes("I am a listed author"));
	assert.ok(document.body.textContent.includes("Associate this name"));
	assert.ok(!document.body.textContent.includes("record authority"));

	const form = document.querySelector('[data-claim-method="author_display_name"]');
	form.dispatchEvent(new SubmitEvent("submit", { bubbles: true, cancelable: true }));
	await tick();
	assert.deepEqual(h.serverWrite.mock.calls[0], [
		"POST",
		"/v1/tools/ada-tool/claims/",
		{ method: "author_display_name", authorName: "Ada Lovelace" }
	]);
	assert.equal(h.backendGetJson.mock.calls.length, 2);
});

test("claim drawer can verify and revoke active proof rows", async () => {
	h.backendGetJson.mockResolvedValue(
		options([
			{
				id: 9,
				toolName: "ada-tool",
				authorName: "Ada",
				requestedRelationship: "maintainer",
				verificationMethod: "toolinfo_url_control",
				verificationStatus: "unverified",
				evidenceUrl: "https://example.org/toolinfo.json"
			}
		])
	);
	h.serverWrite.mockResolvedValue({ ok: true });
	await openClaimDrawer("ada-tool");
	document.querySelector('[data-claim-verify="9"]').click();
	await tick();
	assert.deepEqual(h.serverWrite.mock.calls[0], ["POST", "/v1/claims/9/verify/"]);
	document.querySelector('[data-claim-revoke="9"]').click();
	await tick();
	assert.deepEqual(h.serverWrite.mock.calls[1], ["DELETE", "/v1/claims/9/"]);
});

test("claim drawer ignores an older tool response after a newer tool is opened", async () => {
	let resolveFirst;
	const firstResponse = new Promise((resolve) => {
		resolveFirst = resolve;
	});
	h.backendGetJson.mockReturnValueOnce(firstResponse).mockResolvedValueOnce(options());

	const firstOpen = openClaimDrawer("first-tool");
	await openClaimDrawer("second-tool");
	resolveFirst(
		options([
			{
				id: 1,
				authorName: "Wrong stale person",
				verificationMethod: "author_display_name",
				verificationStatus: "unverified"
			}
		])
	);
	await firstOpen;

	assert.deepEqual(h.backendGetJson.mock.calls, [
		["/v1/tools/first-tool/claim-options/"],
		["/v1/tools/second-tool/claim-options/"]
	]);
	assert.ok(!document.body.textContent.includes("Wrong stale person"));
});

test("claim drawer contains keyboard focus while loading and after a load error", async () => {
	const opener = document.createElement("button");
	document.body.append(opener);
	try {
		opener.focus();
		let rejectOptions;
		h.backendGetJson.mockReturnValueOnce(
			new Promise((_resolve, reject) => {
				rejectOptions = reject;
			})
		);
		const opening = openClaimDrawer("ada-tool");
		const close = document.querySelector(".claim-drawer__close");
		assert.ok(document.activeElement === close, "opening moves focus into the drawer immediately");

		for (const shiftKey of [false, true]) {
			const tab = new KeyboardEvent("keydown", { key: "Tab", shiftKey, bubbles: true, cancelable: true });
			close.dispatchEvent(tab);
			assert.ok(tab.defaultPrevented);
			assert.ok(document.activeElement === close, "Tab wraps while the close button is the only control");
		}

		rejectOptions(new Error("Options request failed"));
		await opening;
		assert.ok(document.querySelector("[data-claim-drawer-body] [role=alert]"));
		assert.ok(document.activeElement === close, "a load error keeps focus in the drawer");

		close.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
		assert.ok(document.activeElement === opener, "Escape restores focus to the opener");
	} finally {
		opener.remove();
	}
});

test("claim drawer restores focus after replacing the control that submitted a claim", async () => {
	h.backendGetJson.mockResolvedValue(options());
	h.serverWrite.mockResolvedValue({ claims: [{ id: 1 }] });
	await openClaimDrawer("ada-tool");
	await tick();

	const form = document.querySelector('[data-claim-method="author_display_name"]');
	const submit = form.querySelector('button[type="submit"]');
	submit.focus();
	form.dispatchEvent(new SubmitEvent("submit", { bubbles: true, cancelable: true }));
	await tick();

	assert.equal(submit.isConnected, false);
	assert.ok(
		document.activeElement === document.querySelector(".claim-drawer__close"),
		"focus returns to the close button when the submitted control is removed"
	);
});
