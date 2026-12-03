# Toolhub Evolved

A companion interface for [Toolhub](https://toolhub.wikimedia.org/) — the
community catalog of Wikimedia tools. It reads **live Toolhub data** from the
public API, adds an Evolved overlay for extra/local data, and can publish
supported writes back to official Toolhub when users sign in with Toolhub OAuth.

> This runs next to Toolhub, not instead of it. Official Toolhub remains the
> catalog source of truth; Evolved stores only complementary overlay data,
> drafts/fallbacks, and real Evolved-owned data that Toolhub does not expose;
> public Evolved-owned records are labeled and review-gated before broad
> visibility.

![Home](docs/screenshots/hero-lean.png)

## Highlights

- **Discovery-first home** — search, persona shortcuts, featured tools, curated lists.
- **Faceted browse** (`/search`) — live Elasticsearch facets (tool type, keywords, audience, language, license, wiki), sort, paginate, shareable URLs.
- **Full tool pages** (`/tools/:name`) — real metadata (wikis, languages, license, links) + related tools, real revision history.
- **API explorer** (`/api-docs`) — curated read-only endpoint forms, formatted JSON responses, and copyable `curl`/`fetch` examples.
- **Source code analysis** (`/my-tools`) — maintainer-submitted source bundles produce redacted, evidence-backed project/API/access/dependency/OAuth suggestions.
- **User-script directory** (`/userscripts`) — the distinct scripts hiding in a wiki's user space, folded out of their per-user copies and ranked by how many people load them.
- **Footer & policy pages** — About, Help, Community, Privacy, Terms, Code of Conduct, API, Feeds.
- **Help maintain Toolhub** (`/contribute`) — a hub linking source, tasks, translation and docs.
- **Wikimedia brand** — Montserrat + Source Serif 4, the 2022 brand palette, all in `tokens.css`.
- **Always-on Evolved layer** — official-first writes, local drafts/fallback overlays, and Evolved-owned signals when they are backed by real data.
- **Accessible & responsive** — keyboard, focus management, AA contrast, no horizontal overflow at any width.

## Architecture

The Flask app (`proxy/app.py`) serves the SPA and the Toolhub Evolved API from
one origin. Scheduled jobs synchronize a local catalog from official Toolhub.
The SPA reads the latest complete replica generation through `/v1/catalog/*`.
Find the supported public read endpoints in the
[OpenAPI schema](https://toolhub-evolved.toolforge.org/v1/catalog/schema/)
and [API explorer](https://toolhub-evolved.toolforge.org/api-docs).

The backend (`proxy/backend/`) uses Toolhub OAuth for sign-in and stores the
official grant server-side. The `/v1/overlay/*` API holds Evolved-local
data, and the `/v1/write/*` lifecycle validates supported writes, checks
Evolved policy, attempts Toolhub, and stores sync and fallback metadata.
See [Production architecture](docs/PRODUCTION.md).

When signed in with Toolhub,
localStorage acts as a synchronous cache of the server overlay: it is pulled from
`GET /v1/overlay/` at boot and overlay mutations write through with
`PUT /v1/overlay/<key>`. Supported create/update/delete actions first call the
backend lifecycle through `/v1/write/*`; when Toolhub rejects a supported
draftable write, Evolved stores a local fallback with Toolhub validation details
so the user's work is not lost.

To generate repository metadata, sign in and open [My tools](https://toolhub-evolved.toolforge.org/my-tools).
Choose a tool or Toolforge project under **Create repository toolinfo.json**,
fill the required fields, and download the validated file. Commit it to your
repository and register its public raw URL in My tools. Copy the generated
**Website footer (HTML)** into your site to link readers to the catalog entry
after it is published. For example, the footer for **Example** links to
`https://toolhub-evolved.toolforge.org/tools/toolforge-example`.

Maintainers can also run deterministic source-code analysis from `/my-tools` or
from the CLI:

```sh
PYTHONPATH=proxy python proxy/analyze_source.py path/to/tool --tool-name my-tool
```

The analyzer reads local text source files, extracts Wikimedia projects, API
usage, access rights, the concrete endpoints it calls (host, path, and the API
action where there is one), external dependencies, lockfile evidence, OAuth
scopes, technology, repository context, and review warnings, then emits deterministic
assessment scores with evidence-backed recommendations. Raw source files are not
stored.

## MCP server

Toolhub Evolved exposes catalog discovery as a stateless HTTP MCP server for use
in LLM-based workflows. Any MCP-capable client can add the endpoint and access
four tools plus a prior-art-review prompt. The endpoint also exposes
locally approved Evolved skill snapshots through the experimental MCP Skills
extension. The public
[`/mcp-server`](https://toolhub-evolved.toolforge.org/mcp-server) guide includes
separate, verified setup examples for Claude Code, Visual Studio Code, Cursor,
and raw HTTP.

```bash
claude mcp add --transport http toolhub-discovery https://toolhub-evolved.toolforge.org/mcp
```

**Tools** — all read-only, no authentication:

- **`search_tools(query, limit=10)`** — any word can match. Tools containing every word rank first. Use 2-3 distinctive words and review the first page.
- **`facet_tools(...)`** — filter tools by technical signals (`dependency`, `api`, `detected_technology`) or catalog metadata (`declared_technology`, `tool_type`, `keyword`, `wiki`, `license`, `ui_language`, `task`, `audience`). Results include tool counts. Legacy `technology` remains an alias for `detected_technology`. Pair facets with text search when metadata may be missing.
- **`list_facet_values(type, value)`** — list the top 100 values of one facet by tool count. Pass an optional exact `value` to look up a rare term, such as `mcp` for `keyword`.
- **`get_tool(name)`** — fetch one tool's full canonical Toolhub record by exact name.

**Prompt**:

- **`prior-art-review`** — guided workflow to evaluate greenfield tool ideas. The prompt characterizes the idea, retrieves via search and facets, and reports findings in three sections: build/reuse/differentiate, adjacent tools, and recommended stack (ranked by adoption). Includes caveat instructions about coverage and facet limitations.

**Skills (experimental)**:

- **`skills/list`** — enumerate independently addressable skills, including multiple skills from one repository. Each entry keeps its complete frontmatter and resource manifest, so project targets, review metadata, and digests remain available without loading file contents.
- **`skills/get`** — refresh one skill manifest by its `SKILL.md` resource URI.
- **`resources/read`** — load one manifest-listed file on demand. The server serves only locally cached bytes and verifies them against the published size and SHA-256 digest; a manifest without cached bytes remains discoverable but is not readable until its resource cache is populated.

Skills stay outside `tools/list` and are identified by their URI rather than by
name alone. This keeps same-named skills in different repositories distinct and
leaves existing catalog-tool clients unchanged.

The endpoint speaks both legacy `initialize`-handshake protocol (2025-06-18 and earlier) and the newer 2026-07-28 stateless revision. Each worker allows 10 requests per rolling second, 60 per rolling minute, and 600 per rolling hour per client IP; in-memory counters are not shared across workers. MCP JSON bodies are capped at 1 MiB, browser Origins are checked, and there are no session cookies or request-time Toolhub calls. Third-party skill scans are static and digest-bound to named human approval; see the public MCP guide and [`docs/deploy-toolforge.md`](docs/deploy-toolforge.md) for the screening policy and deployment details.

**Claude skill** — [`skills/toolhub-discovery/`](skills/toolhub-discovery/) holds an optional skill for Claude Code and claude.ai. It is deliberately thin: the review methodology lives in the `prior-art-review` prompt above, so it reaches every MCP client and has one place to be corrected. What the skill adds is the part a prompt cannot do — it fires on its own when someone starts describing a tool idea, rather than waiting to be invoked by a user who already knows to check. Copy the directory into `~/.claude/skills/` to install it; the MCP server must be configured first.

**Toolhub creation skill** — [`skills/toolhub-creation/`](skills/toolhub-creation/) is a portable agent skill for creating, migrating, and validating repository-owned `toolinfo.json`. It enforces the `toolforge-$PROJECT` naming convention, structured author identities, the core-versus-annotation boundary, and schema 1.2.2 with an offline helper. Copy the directory into the skills location supported by your agent runtime (for example `~/.claude/skills/` or `$CODEX_HOME/skills/`).

## Repository layout

See [CONTRIBUTING.md](CONTRIBUTING.md) for the supported local setup,
validation and review workflow, including the boundary between Evolved work
and canonical upstream Toolhub work.

```
public_html/        ← the static single-page app (served by the proxy)
  index.html        ·  app shell + router mount
  main.js           ·  app boot, link interception, event wiring
  views/            ·  route views and rendering logic
  lib/              ·  shared core, atoms, molecules, and organisms
  styles/           ·  component styles and Wikimedia brand design tokens
proxy/
  app.py            ·  Flask: serves the SPA + read-only /api proxy to Toolhub
  requirements.txt  ·  Flask + requests
tools/
  deploy.sh         ·  Toolforge update helper
TOKENS.md           ·  design-token reference + contribution rules
docs/
  I18N.md              ·  source-message rules and translatewiki readiness notes
  FEATURES.md          ·  generated feature listing from public_html/views/experiments.js
  HYBRID-FEATURE-PLAN.md · feature-by-feature backend realization plan
  PLAN.md              ·  the comprehensive roadmap (ship lane + experiments lane)
  AUDIT-i18n-a11y.md   ·  detailed i18n / accessibility findings
  deploy-toolforge.md  ·  step-by-step Toolforge deployment
  USERSCRIPTS.md       ·  the user-space script census, collapse rules, and directory
  screenshots/         ·  reference images
LICENSE             ·  GNU GPL v3.0-or-later
```

## Roadmap

See **[docs/PLAN.md](docs/PLAN.md)** for the original demonstrator roadmap and
**[docs/PRODUCTION.md](docs/PRODUCTION.md)** for the production architecture.
The current direction is hybrid: official Toolhub remains the catalog source of
truth, scheduled jobs publish complete generations into Evolved's local read
replica, supported signed-in writes use official Toolhub OAuth, and Evolved
keeps a local overlay for drafts, fallback state, and features the official API
does not expose. The feature-by-feature realization plan lives in
**[docs/HYBRID-FEATURE-PLAN.md](docs/HYBRID-FEATURE-PLAN.md)**.

## Run locally

Run the Flask app to serve the SPA and local catalog endpoints:

```sh
cd proxy
python3 -m venv venv && venv/bin/pip install -r requirements.txt
export TOOLHUB_INSECURE_COOKIES=1   # local dev over http: relax Secure cookies
venv/bin/python app.py
# → http://localhost:8000/   (serves the SPA and local catalog API)
```

`TOOLHUB_INSECURE_COOKIES=1` marks the process as local development. Without it
the app refuses to start unless `TOOLHUB_SECRET_KEY` is set, so a production
deployment can never fall back to a per-process session key (see
[docs/RUNBOOK.md](docs/RUNBOOK.md)).

To test signed-in Evolved pages without a real Toolhub OAuth application, enable
the loopback-only development sign-in before starting Flask:

```sh
export TOOLHUB_DEV_LOGIN=1
export TOOLHUB_DEV_USERNAME=Schiste   # optional display name
```

Then open `/oauth/dev-login?next=/my-tools` on `localhost` or `127.0.0.1`. This
creates only an Evolved-local session; official Toolhub writes remain disabled
until you sign in through real Toolhub OAuth.

## Deploy to Wikimedia Toolforge

See **[docs/deploy-toolforge.md](docs/deploy-toolforge.md)**. In short: create a tool,
clone this repo, point the `python3.13` webservice entrypoint at `proxy/`, build the
virtualenv inside the runtime image, and start the webservice.

## Quality gates

Every push runs the full suite in CI (`.github/workflows/ci.yml`):

Run `npm run preflight` before the expensive suites. It executes independent
static, hygiene, secret, and available Python checks concurrently, reports all
deterministic failures together, and leaves Vitest/pytest/Playwright for one
final verification pass after those issues are fixed.

- **Formatting / lint** — Prettier, ESLint (architecture-boundary rules + license
  headers, zero warnings), Stylelint (design-token enforcement), cspell.
- **Types** — `tsc --checkJs` in **full strict mode** across the whole app.
- **Tests** — Vitest (happy-dom), with a V8 **coverage ratchet** aimed explicitly
  at 100 %; Playwright e2e (smoke + axe accessibility). The floors live in
  `.coverage-ratchet.json`, which `vitest.config.mjs` reads directly — they are
  deliberately not restated here, because a second copy drifts. They may only
  rise; `npm run coverage:update` records improvements without ever lowering one.
- **Hygiene** — knip (dead code), jscpd (duplication), a small AST checker
  (`tools/checks.mjs`: XSS, a11y, dead code, floating promises, HTML balance),
  `npm run i18n:check`, a JS payload budget, gitleaks secret scanning, and
  `npm audit --audit-level=moderate`.
- **Proxy** — ruff (`select = ALL`, incl. flake8-bandit security), pip-audit for
  both runtime and quality-tool requirements, weekly grouped Dependabot updates,
  pytest with a literal 100 % statement-and-branch coverage gate, and a test
  asserting the CSP + security headers.

**Mutation testing** (Stryker) runs weekly (`.github/workflows/mutation.yml`)
over `public_html/**`, sharded across a matrix because one full-scope run does not
fit in a job. Each shard declares a **floor** — the score it may not drop below,
seeded from what that shard measured — rather than the whole app answering to one
threshold; the shards range from about 22 % to 100 %, so a single number could only
ever be wrong for most of them. Raise a floor when you write tests that earn it.
The handful of genuinely equivalent mutants carry documented `// Stryker disable`
comments — the project's only in-code suppressions — indexed in
[EQUIVALENTS.md](EQUIVALENTS.md).

Python mutation testing runs separately each Tuesday over the backend's
authorization, CSRF/rate-limit, token encryption, outbound-request, official
write, synchronization, enrichment, and source-assessment decisions. Mutmut's
machine-readable result is checked against `.python-mutation-ratchet.json`;
untested, suspicious, interrupted, or segfaulting mutants fail independently of
the score, so infrastructure failures cannot masquerade as weak assertions. The
initial full measurement caught 3,404 of 5,563 mutants (61.19 %); that committed
floor may only rise as surviving mutants gain stronger assertions.

## Local hooks

The hooks live in `.githooks/`, not `.git/hooks/`, so git has to be pointed at
them once per clone:

```sh
npm run hooks:install
```

That sets `core.hooksPath`, installs the npm and Playwright dependencies, and
builds `.quality/python` from the same pinned requirements CI uses. Afterwards
`pre-commit` runs lint-staged over the staged files and `pre-push` runs eslint,
prettier, the AST checks, and the feature-doc freshness check.

### Aethyme broker (optional)

Several AI agent sessions sometimes share this working tree. The Aethyme broker
coordinates them, and two pieces of it are committed: the policy in
`.aethyme/config.toml` and `.aethyme/gates.toml`, and a shim in
`.githooks/pre-commit` that runs the gates matching your staged files and blocks
the commit when one fails. The shim resolves `aethyme` from `PATH`, so
contributors without it installed are skipped entirely — nothing to opt out of.

The agent-facing files are generated from this repository's Aethyme policy and
onboarding overrides and are committed here. Do not edit generated files
directly. After changing an override, use the version pinned in
`.aethyme/engine-version` to regenerate and verify the repository policy and
generated outputs:

```sh
aethyme deploy --repo .
aethyme deploy verify --repo .
aethyme deploy verify --repo . --generated-only
```

Agents then take an isolated worktree with
`aethyme broker start --task "<task>"` and merge it back through the gates with
`aethyme broker submit --session <id>`, rather than editing this checkout
directly.

## License

GNU General Public License v3.0 or later (GPL-3.0-or-later). See [LICENSE](LICENSE).

Catalog data shown is sourced from the Toolhub API and is released under CC0 by the
Wikimedia community; the Wikimedia brand assets follow the
[Wikimedia brand guidelines](https://meta.wikimedia.org/wiki/Brand).
