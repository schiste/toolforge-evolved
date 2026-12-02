// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { test } from "vitest";

test("stylesheets resolve required custom properties in the default theme", () => {
	const directory = "public_html/styles";
	const declared = new Set();
	const required = [];
	for (const file of readdirSync(directory).filter((name) => name.endsWith(".css"))) {
		const css = readFileSync(join(directory, file), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
		const base = css.replace(/:root\[data-theme="dark"\]\s*\{[^}]*\}/g, "");
		for (const match of base.matchAll(/(--[\w-]+)\s*:/g)) declared.add(match[1]);
		for (const match of css.matchAll(/var\(\s*(--[\w-]+)\s*\)/g)) required.push([file, match[1]]);
	}
	const unresolved = required.filter(([, name]) => !declared.has(name));
	assert.deepEqual(unresolved, []);
});
