// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "vitest";
import {
	scanA11y,
	scanBalance,
	scanComments,
	scanCssDirection,
	scanFloating,
	scanTemplates,
	scanText
} from "../../tools/checks.mjs";

test("the CLI runs in a checkout whose path contains spaces", () => {
	const checkout = mkdtempSync(join("tools", "checks path "));
	try {
		copyFileSync("tools/checks.mjs", join(checkout, "checks.mjs"));
		mkdirSync(join(checkout, "public_html"));
		writeFileSync(join(checkout, "public_html/index.html"), '<a href="/#/search">Search</a>');
		execFileSync("git", ["init", "--quiet"], { cwd: checkout });
		execFileSync("git", ["add", "public_html/index.html"], { cwd: checkout });

		const result = spawnSync(process.execPath, ["checks.mjs"], { cwd: checkout, encoding: "utf8" });
		assert.equal(result.status, 1);
		assert.match(result.stderr, /public_html\/index\.html:1 .*hash-router/);
	} finally {
		rmSync(checkout, { recursive: true, force: true });
	}
});

test("scanText flags external _blank links without rel=noopener", () => {
	const bad = `<a href="https://x.test" target="_blank">x</a>`;
	const issues = scanText(bad, "f.js");
	assert.equal(issues.length, 1);
	assert.match(issues[0].message, /rel="noopener"/);
	assert.equal(issues[0].line, 1);
});

test("scanText accepts _blank links that set rel=noopener", () => {
	const ok = `<a href="https://x.test" target="_blank" rel="noopener nofollow">x</a>`;
	assert.deepEqual(scanText(ok, "f.js"), []);
});

test("scanText trusts a templated rel value", () => {
	const ok = `<a href="\${u}" target="_blank" rel="\${EXTERNAL_REL}">x</a>`;
	assert.deepEqual(scanText(ok, "f.js"), []);
});

test("scanText flags hash-router URLs", () => {
	const bad = `line1\n<a href="/#/search">Search</a>`;
	const issues = scanText(bad, "f.js");
	assert.equal(issues.length, 1);
	assert.match(issues[0].message, /hash-router/);
	assert.equal(issues[0].line, 2);
});

test("scanText passes clean internal links", () => {
	assert.deepEqual(scanText(`<a href="/search">Search</a>`, "f.js"), []);
});

// Fixtures use escaped \${ / \` so the literal source text contains real
// template interpolations without tripping no-template-curly-in-string.
test("scanTemplates flags a raw risky-field interpolation in HTML", () => {
	const code = `export const v = (t) => \`<h2>\${t.title}</h2>\`;`;
	const issues = scanTemplates(code, "v.js");
	assert.equal(issues.length, 1);
	assert.match(issues[0].message, /unescaped interpolation/);
	assert.equal(issues[0].line, 1);
});

test("scanTemplates accepts esc(), components, and bare vars", () => {
	const code = `export const v = (t, rows) => \`<h2>\${esc(t.title)}</h2>\${icon('x')}\${rows}<b>\${t.count}</b>\`;`;
	assert.deepEqual(scanTemplates(code, "v.js"), []);
});

test("scanTemplates ignores non-HTML template literals", () => {
	const code = `export const u = (t) => \`/tools/\${t.title}\`;`; // a URL, no HTML tag
	assert.deepEqual(scanTemplates(code, "u.js"), []);
});

test("scanTemplates accepts non-risky member access (config/CSS)", () => {
	const code = `export const v = (opts) => \`<input type="\${opts.type}" rows="\${opts.rows}">\`;`;
	assert.deepEqual(scanTemplates(code, "v.js"), []);
});

test("scanTemplates sees risky fields inside ternary/logical", () => {
	const code = `export const v = (t) => \`<p>\${t.deprecated ? t.name : ""}</p><i>\${t && t.description}</i>\`;`;
	assert.equal(scanTemplates(code, "v.js").length, 2);
});

// ---- scanA11y -------------------------------------------------------------
test("scanA11y flags <img> with no alt and accepts decorative alt=''", () => {
	assert.match(scanA11y(`<img src="x.png">`, "f.js")[0].message, /alt attribute/);
	assert.deepEqual(scanA11y(`<img src="x.png" alt="">`, "f.js"), []);
	assert.deepEqual(scanA11y(`<img src="x.png" alt="A logo">`, "f.js"), []);
});

test("scanA11y flags a placeholder-only form control", () => {
	const issues = scanA11y(`<input type="search" placeholder="Search…">`, "f.js");
	assert.equal(issues.length, 1);
	assert.match(issues[0].message, /accessible name/);
});

test("scanA11y accepts every labelling pattern, literal or interpolated", () => {
	assert.deepEqual(scanA11y(`<label>Name <input type="text"></label>`, "f.js"), []); // wrapping
	assert.deepEqual(scanA11y(`<label for="q">Q</label><input id="q" type="search">`, "f.js"), []); // for/id
	assert.deepEqual(scanA11y(`<input type="search" aria-label="Search tools">`, "f.js"), []); // aria-label
	assert.deepEqual(scanA11y(`<input type="search" aria-label="\${i18n('search')}">`, "f.js"), []); // i18n lookup
	assert.deepEqual(scanA11y(`<select aria-labelledby="lbl"><option>a</option></select>`, "f.js"), []);
});

test("scanA11y ignores self-named inputs (submit/hidden/button/reset)", () => {
	assert.deepEqual(scanA11y(`<input type="submit" value="Go"><input type="hidden" name="t">`, "f.js"), []);
});

test("scanA11y flags positive tabindex but not 0 or -1", () => {
	assert.match(scanA11y(`<div tabindex="3">x</div>`, "f.js")[0].message, /positive tabindex/);
	assert.deepEqual(scanA11y(`<div tabindex="0">x</div><main tabindex="-1"></main>`, "f.js"), []);
});

test("scanA11y does not treat a CSS selector string as a tabindex element", () => {
	const code = `const SEL = 'a[href],button:not([tabindex="-1"])';`;
	assert.deepEqual(scanA11y(code, "f.js"), []);
});

test("scanA11y flags an icon-only control but not one with visible text or a name", () => {
	assert.match(scanA11y(`<button type="button">\${icon("close")}</button>`, "f.js")[0].message, /icon-only/);
	assert.deepEqual(scanA11y(`<button type="button" aria-label="Close">\${icon("close")}</button>`, "f.js"), []);
	assert.deepEqual(scanA11y(`<button type="button">\${icon("add")} <span>Add</span></button>`, "f.js"), []);
	assert.deepEqual(scanA11y(`<a href="/x">\${icon("ext")} Profile</a>`, "f.js"), []);
});

// ---- scanComments (commented-out code) ------------------------------------
test("scanComments flags disabled statements, blocks, imports, and block comments", () => {
	assert.match(scanComments(`// foo(x);`, "f.js")[0].message, /commented-out code/);
	assert.equal(scanComments(`// if (ready) {\n//   start();\n// }`, "f.js").length, 1);
	assert.equal(scanComments(`// import { x } from "./y.js";`, "f.js").length, 1);
	assert.equal(scanComments(`/* const n = 1; */`, "f.js").length, 1);
	assert.equal(scanComments(`x = 1; // n--;`, "f.js").length, 1);
});

test("scanComments ignores prose, JSDoc types, and bare identifiers", () => {
	assert.deepEqual(scanComments(`// url -> { data, ts }`, "f.js"), []); // prose, not valid JS
	assert.deepEqual(scanComments(`/** @returns {{ a: string }[]} */\nexport const f = () => [];`, "f.js"), []);
	assert.deepEqual(scanComments(`// returns the count.`, "f.js"), []);
	assert.deepEqual(scanComments(`// done;`, "f.js"), []); // bare identifier, not an action
	assert.deepEqual(scanComments(`// Wrap user data in esc() before use.`, "f.js"), []);
});

test("scanComments reports the comment's line number", () => {
	const issues = scanComments(`const ok = 1;\n\n// legacyInit();`, "f.js");
	assert.equal(issues.length, 1);
	assert.equal(issues[0].line, 3);
});

// ---- scanFloating (unhandled async data calls) ----------------------------
test("scanFloating flags a bare data-fetch call", () => {
	const issues = scanFloating(`async function f() { apiGet("/tools/"); }`, "f.js");
	assert.equal(issues.length, 1);
	assert.match(issues[0].message, /floating promise/);
});

test("scanFloating accepts await/return/assignment/.catch/void", () => {
	assert.deepEqual(scanFloating(`async function f() { await apiGet("/x"); }`, "f.js"), []);
	assert.deepEqual(scanFloating(`function f() { return getTool("x"); }`, "f.js"), []);
	assert.deepEqual(scanFloating(`async function f() { const d = await paginate("/x"); return d; }`, "f.js"), []);
	assert.deepEqual(scanFloating(`function f() { apiGet("/x").catch(() => {}); }`, "f.js"), []);
	assert.deepEqual(scanFloating(`function f() { void getToolsByName(["a"]); }`, "f.js"), []);
});

test("scanFloating ignores void UI functions and unrelated calls", () => {
	assert.deepEqual(scanFloating(`function h() { render(); refreshHome(); }`, "f.js"), []);
	assert.deepEqual(scanFloating(`function h() { doThing(); store.set("k", 1); }`, "f.js"), []);
});

// ---- scanBalance (HTML well-formedness) -----------------------------------
test("scanBalance flags an unclosed or mis-nested tag in a template", () => {
	assert.match(scanBalance("export const v = `<div><span>x</span>`;", "f.js")[0].message, /unclosed <div>/);
	assert.match(scanBalance("export const v = `<div><b>x</div></b>`;", "f.js")[0].message, /<\/div> closes <b>/);
});

test("scanBalance accepts balanced templates, void elements, and self-closing", () => {
	assert.deepEqual(scanBalance("export const v = `<div><span>x</span></div>`;", "f.js"), []);
	assert.deepEqual(scanBalance('export const v = `<p>a<br>b<img src="z.png"></p>`;', "f.js"), []);
	assert.deepEqual(scanBalance('export const v = `<input type="text" />`;', "f.js"), []);
});

test("scanBalance treats interpolations as opaque (fragments + dynamic tags don't trip it)", () => {
	// Backtick fixtures with escaped \${ / \` so the source text holds real
	// template interpolations (matching the scanComments/scanFloating fixtures).
	assert.deepEqual(scanBalance(`export const v = (c) => \`<ul>\${c ? "<li>x</li>" : ""}</ul>\`;`, "f.js"), []);
	assert.deepEqual(scanBalance(`export const v = (c) => \`<div>\${c ? "<span>" : "</span>"}</div>\`;`, "f.js"), []);
	assert.deepEqual(
		scanBalance(`export const v = (tag, body) => \`<\${tag} class="x">\${body}</\${tag}>\`;`, "f.js"),
		[]
	);
});

test("scanBalance checks raw HTML files whole", () => {
	assert.deepEqual(scanBalance("<main><p>hi</p></main>", "index.html"), []);
	assert.match(scanBalance("<main><p>hi</main>", "index.html")[0].message, /unclosed <p>|<\/main> closes <p>/);
});

// ---- scanCssDirection (RTL logical CSS guard) -----------------------------
test("scanCssDirection flags physical left/right properties and values", () => {
	const css = `
.a {
	margin-left: 1rem;
	border-right-color: red;
	left: 0;
	text-align: right;
	float: left;
}`;
	const issues = scanCssDirection(css, "x.css");
	assert.equal(issues.length, 5);
	assert.match(issues[0].message, /margin-left/);
	assert.match(issues[1].message, /border-right-color/);
	assert.match(issues[2].message, /"left"/);
	assert.match(issues[3].message, /text-align: right/);
	assert.match(issues[4].message, /float: left/);
	assert.equal(issues[0].line, 3);
});

test("scanCssDirection accepts logical CSS and ignores comments/custom properties", () => {
	const css = `
.ok {
	/* margin-left: old value; */
	--card-left-accent: 1;
	margin-inline-start: 1rem;
	border-inline-end-color: red;
	inset-inline-end: 0;
	text-align: start;
	float: inline-end;
}
/* block
   right: 0;
*/`;
	assert.deepEqual(scanCssDirection(css, "x.css"), []);
});
