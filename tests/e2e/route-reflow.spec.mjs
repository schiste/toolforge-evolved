// SPDX-License-Identifier: GPL-3.0-or-later
import { expect, test } from "@playwright/test";
import { useSmokeServer } from "./harness.mjs";

const routes = [
	{ path: "/", selector: ".search__btn" },
	{ path: "/tools/toolforge-admin", selector: ".toolpage__freshness" },
	{ path: "/about", selector: ".prose code" },
	{ path: "/api", selector: ".prose code" },
	{ path: "/health-score", selector: ".prose code" },
	{ path: "/feeds", selector: ".prose code" },
	{ path: "/crawler-history", selector: "table.runs th" }
];

test.describe("public route reflow", () => {
	const smoke = useSmokeServer();

	for (const { path, selector } of routes) {
		test(`${path} keeps its content within a narrow viewport`, async ({ page }) => {
			await page.setViewportSize({ width: 320, height: 800 });
			await page.addInitScript(() => localStorage.setItem("toolhub-whats-new-never", "1"));
			await page.goto(new URL(path, smoke.url).href);
			await expect(page.locator("#view")).toHaveAttribute("aria-busy", "false");
			await expect(page.locator(selector).first()).toBeVisible();

			const widths = await page.evaluate(() => ({
				viewport: document.documentElement.clientWidth,
				document: document.documentElement.scrollWidth
			}));
			expect(widths.document).toBeLessThanOrEqual(widths.viewport);
		});
	}
});
