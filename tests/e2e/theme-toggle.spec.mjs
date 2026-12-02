// SPDX-License-Identifier: GPL-3.0-or-later
import { expect, test } from "@playwright/test";
import { useSmokeServer } from "./harness.mjs";

test.describe("theme picker keyboard behavior", () => {
	const smoke = useSmokeServer();

	test("keeps focus and selects the other radio on each arrow key", async ({ page }) => {
		await page.emulateMedia({ colorScheme: "light" });
		await page.addInitScript(() => localStorage.setItem("toolhub-whats-new-never", "1"));
		await page.goto(new URL("/about", smoke.url).href);
		await expect(page.locator("#view")).toHaveAttribute("aria-busy", "false");

		const picker = page.getByRole("radiogroup", { name: "Color theme" });
		const light = picker.getByRole("radio", { name: "Light theme" });
		const dark = picker.getByRole("radio", { name: "Dark theme" });
		await expect(light).toBeChecked();
		await expect(dark).toHaveAttribute("tabindex", "-1");

		await light.focus();
		await page.keyboard.press("Space");
		await expect(light).toBeFocused();
		const focusColors = await light.evaluate((option) => {
			const style = getComputedStyle(option);
			return { outline: style.outlineColor, background: style.backgroundColor };
		});
		expect(focusColors.outline).not.toBe(focusColors.background);
		for (const [key, active, inactive] of [
			["ArrowRight", dark, light],
			["ArrowDown", light, dark],
			["ArrowLeft", dark, light],
			["ArrowUp", light, dark]
		]) {
			await page.keyboard.press(key);
			await expect(active).toBeChecked();
			await expect(active).toBeFocused();
			await expect(active).toHaveAttribute("tabindex", "0");
			await expect(inactive).toHaveAttribute("tabindex", "-1");
		}

		await page.emulateMedia({ colorScheme: "dark" });
		await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
		await expect(light).toBeChecked();
		await expect(light).toBeFocused();
	});
});
