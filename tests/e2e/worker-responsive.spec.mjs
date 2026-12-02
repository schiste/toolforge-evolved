// SPDX-License-Identifier: GPL-3.0-or-later
import { expect, test } from "@playwright/test";
import { useSmokeServer } from "./harness.mjs";

test.describe("background workers responsive layout", () => {
	const smoke = useSmokeServer();

	test("keeps the open status definitions within a narrow viewport", async ({ page }) => {
		await page.setViewportSize({ width: 320, height: 800 });
		await page.addInitScript(() => localStorage.setItem("toolhub-whats-new-never", "1"));
		await page.route("**/v1/workers/", (route) =>
			route.fulfill({
				json: {
					workers: [{ name: "catalog-sync", status: "healthy" }],
					definitions: {
						healthy: "A successful run was recorded recently enough to meet the expected schedule."
					}
				}
			})
		);

		await page.goto(new URL("/workers", smoke.url).href);
		await page.getByText("How these states are decided").click();
		const definition = page.getByText(
			"A successful run was recorded recently enough to meet the expected schedule."
		);
		await expect(definition).toBeVisible();

		const widths = await definition.evaluate((element) => ({
			definitionRight: element.getBoundingClientRect().right,
			viewport: document.documentElement.clientWidth,
			document: document.documentElement.scrollWidth
		}));
		expect(widths.definitionRight).toBeLessThanOrEqual(widths.viewport);
		expect(widths.document).toBeLessThanOrEqual(widths.viewport);
	});
});
