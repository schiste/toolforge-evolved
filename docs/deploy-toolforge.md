# Deploying to Wikimedia Toolforge

Toolhub Evolved runs as a small **Python (Flask) webservice** that does two things
(`proxy/app.py`):

1. Serves the static single-page app from `public_html/`.
2. Serves read-only `GET /v1/catalog/*` from the latest complete local replica;
   public page rendering performs no request-time Toolhub network calls. Legacy
   `GET /api/*` compatibility reads are local-cache-only.
3. Hosts the remaining `/v1/*` Evolved APIs and the `/v1/write/*` official-first
   lifecycle that performs Toolhub writes with the signed-in user's OAuth grant
   and stores Evolved fallback metadata when appropriate.

The tool graph remains compatible with the same single Python webservice: graph
payloads and cache entries are generated server-side, while maps above 600 nodes
settle in a versioned same-origin browser Worker using Barnes-Hut repulsion. The
worker is copied into `dist/` by the existing pure-Python production build and
is allowed explicitly by the strict `worker-src 'self'` CSP directive.

The app uses clean History API routes (`/search`, `/tools/:name`, etc.). The
Flask webservice serves real files when present and falls back to `index.html`
for non-API paths, and the app shell uses root-relative assets so direct loads
and refreshes work on every app route.

## Prerequisites

- A [Wikimedia developer account](https://www.mediawiki.org/wiki/Developer_access).
- A Toolforge **tool** account (e.g. `toolhub-evolved`), created at
  [toolsadmin.wikimedia.org](https://toolsadmin.wikimedia.org/), served at
  `https://toolhub-evolved.toolforge.org/`.

## MCP skill delivery

The exact-SHA deploy publishes the reviewed `skills/toolhub-discovery` bundle
from the release commit before restarting. The checked-in bundle digest must
match the files returned by `proxy/publish_skill.py --check-only`. When the
first-party bundle changes, review its new digest and update the
`skill_digest` in `tools/deploy.sh` in the same commit.

The production smoke check searches the public skill catalog, follows the
published snapshot URI to the MCP manifest, and compares each file returned
by `resources/read` with the corresponding release file. A missing catalog
reference or a digest mismatch fails the release smoke check.

## First-time deploy

```sh
ssh login.toolforge.org
become toolhub-evolved

# 1. Clone the repo
git clone https://github.com/schiste/toolhub-evolved.git ~/repo

# 2. Point the python webservice entrypoint at proxy/
mkdir -p ~/www/python
ln -sfn ~/repo/proxy ~/www/python/src

# 3. Build the virtualenv INSIDE the runtime image (bastions can't create venvs).
#    Either run these in `webservice python3.13 shell`, or non-interactively:
webservice python3.13 shell -- bash -lc '\
  python3 -m venv ~/www/python/venv && \
  ~/www/python/venv/bin/pip install -r ~/repo/proxy/requirements.txt'

# 4. Start the webservice
webservice python3.13 start

# → https://<toolname>.toolforge.org/
```

## Production backend (database, sign-in, crawler)

The webservice also hosts the site's own backend (`proxy/backend/`): Toolhub
OAuth sign-in, local overlay storage, and official Toolhub write forwarding.
It activates fully once configured:

1. Create the ToolsDB database and set the env vars (`TOOLHUB_DB_URL`,
   `TOOLHUB_SECRET_KEY`, `TOOLHUB_OAUTH_CLIENT_ID`,
   `TOOLHUB_OAUTH_CLIENT_SECRET`, `TOOLHUB_DB_NAME`) with
   `toolforge envvars create` — the full table and the Toolhub OAuth steps
   are in [`RUNBOOK.md`](RUNBOOK.md).
   Set `TOOLHUB_EVOLVED_BASE_URL=https://<toolname>.toolforge.org` if the
   callback URL needs to be forced. Optional
   `TOOLHUB_EVOLVED_REVIEWER_USERS` and `TOOLHUB_EVOLVED_ADMIN_USERS` env vars
   can promote Toolhub-authenticated users into Evolved-only reviewer/operator
   roles without granting them any additional official Toolhub rights.
2. Load the scheduled jobs (hourly crawler, six-hourly Toolhub catalog
   `toolinfo.json` discovery, six-hourly official crawler source indexing,
   six-hourly coordinated official-account/catalog projection, minutely cache
   invalidator/prewarmer, nightly backup):
   `toolforge jobs load ~/repo/jobs.yaml`.
   Deploys restart and smoke against the last complete projections, then queue
   the same freshness-gated coordinator. It refreshes independent upstream
   inputs concurrently and publishes the derived identity graph only after all
   required generations succeed. Failed maintenance therefore preserves the
   last-good public data without delaying an otherwise healthy code release.

    `toolforge jobs load` recreates a job only when its _definition_ changes, so
    a continuous job keeps the code its pod imported at start. `deploy.sh`
    therefore restarts every job `jobs.yaml` marks `continuous: true`; scheduled
    jobs need no restart, since each run gets a fresh pod. A deploy that warns it
    could not restart one is telling you that worker is still serving the
    previous release until you run `toolforge jobs restart <name>` yourself.

Unconfigured, the site still runs — live read interface plus signed-out read-only
mode, with `/oauth/login` answering 503 and official write endpoints returning
`reauth: true` until the user has a stored Toolhub grant.

## Configuring ProxyFix for rate limiting

Rate limiting on faceted discovery endpoints (`/v1/facets/tools/` and
`/v1/facets/values/`) uses `request.remote_addr` to identify clients. Behind
Toolforge's ingress, this is always the proxy's address unless ProxyFix is
configured — without it, one global bucket limits the entire tool to 120 requests
per minute.

**To measure and enable ProxyFix:**

1. Open `https://toolhub-evolved.toolforge.org/v1/debug/forwarded/` **from a
   signed-in browser session** on a machine whose public IP you know (the route is
   `@login_required`, so an unauthenticated curl gets a redirect and a misleading
   result). The response shows `candidates` — possible hop counts.

2. Look for the row where `address` matches your known public IP (the route's
   docstring explains which column each hop count produces). Note that row's `hops`
   value.

3. Set the environment variable `TOOLHUB_PROXYFIX_X_FOR=<hops>` in the tool
   account's env file via `toolforge envvars edit` (see `RUNBOOK.md`).

4. Delete `/v1/debug/forwarded/` to remove the temporary debug route (see its
   docstring for the `@app.route` line to remove from `proxy/backend/v1.py`).

5. Restart the webservice: `webservice restart`.

Test: after restart, visit `/v1/debug/forwarded/` again from the same IP. It
should now show `403 Forbidden` (the route is no longer registered). The rate
limiter is now active.

## MCP server

The `/mcp` endpoint (POST only) exposes catalog discovery as a stateless HTTP MCP
server for use in LLM workflows. It requires the same ProxyFix configuration as
the facets endpoints. Each worker enforces independent per-client-IP rolling caps
of 10 requests per second, 60 per minute, and 600 per hour, separate from the
120-per-minute facets limit. Counters are in memory, reset on worker restart, and
are not shared across workers, so the aggregate allowance can be higher when
requests are distributed across multiple workers. MCP JSON request bodies are
limited to 1 MiB. The endpoint accepts browser Origin only from
`https://toolhub-evolved.toolforge.org`; non-browser clients may omit Origin. The
four existing tools and the additive Skills extension read the synchronized
local catalog database; serving an MCP request never contacts Toolhub. Browser
visitors who open `/mcp` with GET receive a JSON 405 response pointing to the
public setup guide at `/mcp-server`.

The Skills extension declares `io.modelcontextprotocol/skills`. Search for
published skills in Browse Skills, `GET /v1/catalog/artifacts/?artifact_type=skill`,
or the MCP `search_tools` result. Tool records can also link to a published
skill. Copy its full resource URI into `skills/get` to read provenance and the
file manifest, then call `resources/read` separately for each needed file. The
URI pins the digest, so a repository can publish several skills and multiple
repositories can use the same name. The provider serves approved bytes from the
local database, verifies requested file digests, and performs no upstream fetch
during an MCP request.

### Review and publish a third-party skill

The repository-analysis worker statically screens discovered bundles for
sensitive-data collection, restricted local-store access, external transfers
that could expose or extract sensitive data, private-context disclosure, prompt
injection or attempts to override higher-priority messages, role-like prompt
markers, concealment, dynamic or remote code execution, active markup, secret
or repository metadata access, and opaque files or files that cannot be reviewed. Findings include
the rule and file location. The scanner does not execute skill code. Use the same
commit and source reported by the worker to review the entire bundle in a local
clone. Static checks can miss harmful behavior and can flag examples quoted in
documentation; findings are risk signals, and a clean scan is not a safety
guarantee. Approval by a named reviewer applies to the exact digest and current
screening policy. Changed content or a policy upgrade requires a fresh review and
approval before the bundle can be published or served again.

Screening is bounded to 512 files, 16 MiB total bundle size, and 256 KiB per
file; at most 24 findings are retained. A bundle that exceeds a scan limit is
incomplete and cannot be approved or published. The Flask request-body cap for
MCP JSON-RPC is 1 MiB.

```bash
python proxy/publish_skill.py --repo-dir "$skill_checkout" --root "$skill_root" \
  --source "$skill_source" --revision "$skill_revision" --check-only
```

Use the full commit SHA for `skill_revision` and supply the clone's origin for
`skill_source`. The command prints the digest, result and any redacted findings.
With `TOOLHUB_DB_URL` configured for the intended environment, repeat the command
with `--approve-digest "$skill_digest" --reviewer "$skill_reviewer"` in place
of `--check-only`. Add `--tool "$tool_name"` once per catalog tool the skill
should link to. A staged or quarantined update leaves the last approved version
available. To remove an approved version from discovery and resource reads, use
`--withdraw-digest "$skill_digest" --reviewer "$skill_reviewer"` with the
published revision and source. Replaying a deployment cannot revive the
withdrawn digest. An operator can approve a different bundle after reviewing
its new digest.

**Testing conformance locally:**

1. Run the Flask app locally with `export TOOLHUB_INSECURE_COOKIES=1 && python
proxy/app.py`.
2. Run the official MCP inspector client (node 18+):

```bash
npx @modelcontextprotocol/inspector --cli --transport http \
  --method tools/list http://localhost:8000/mcp
npx @modelcontextprotocol/inspector --cli --transport http \
  --method tools/call --tool-name search_tools --tool-arg query=citation \
  http://localhost:8000/mcp
npx @modelcontextprotocol/inspector --cli --transport http \
  --method prompts/list http://localhost:8000/mcp
npx @modelcontextprotocol/inspector --cli --transport http \
  --method skills/list http://localhost:8000/mcp
```

3. Verify valid JSON-RPC responses with the correct protocol version
   (`2026-07-28` or legacy `2025-*-*` depending on the client).

After deploy, re-run these commands against `https://toolhub-evolved.toolforge.org/mcp`
to verify it is live.

## SHA-locked local release

Run the release coordinator from a local checkout after the candidate commit is on `main`. It uses the operator's existing `gh` login and SSH/Toolforge `become` access; it does not store a Toolforge credential in GitHub Actions.

Start with the read-only preflight:

```sh
python3 tools/release.py --sha <full-main-commit-sha> --dry-run
```

It requires the full lowercase SHA, confirms GitHub `main` still points to it, waits for successful `CI` and `CodeQL` push runs on `main` for that exact SHA, checks that the Toolforge checkout is clean and on `main`, reads the public deployment manifest, and runs the documented non-mutating production smoke probes. It does not call `tools/deploy.sh`.

After reviewing that output, the explicit deployment command is:

```sh
python3 tools/release.py --sha <same-full-sha> --approve-sha <same-full-sha>
```

The approval value must exactly equal the requested SHA. The coordinator rechecks `main`, invokes the existing deploy script over SSH as `toolhub-evolved`, and passes `TOOLHUB_DEPLOY_EXPECTED_SHA`. The deploy script refuses a missing or invalid SHA, rechecks that the Toolforge checkout is clean and on `main`, then refuses a pulled `HEAD` that differs from the approved SHA before migrations, build, or restart. The coordinator then waits for the public manifest to report the exact SHA and reruns readiness, catalog, capabilities, and anonymous write-guard smoke checks. If that SHA is already served, the command is idempotent: it verifies that the manifest and Toolforge checkout agree, then runs smoke checks without redeploying.

The command fails closed if required checks are missing or unsuccessful, `main` moves, the Toolforge checkout is dirty/off-branch, SSH/`become` fails, or production cannot be verified. Fix the condition and select a fresh candidate SHA that is currently on `main`; wait for successful CI and CodeQL runs for that exact SHA and obtain approval for it. Never reuse an SHA that is no longer on `main` or checks/approval from a different SHA. The helper's SHA check does not prove that CI passed or that a human approved deployment; do not invoke it directly as a substitute for the coordinator. The workflow does not merge or push commits.

## Updating after a change

Use the [SHA-locked local release](#sha-locked-local-release) above for normal updates. Do not combine a manual `git pull` with a separate webservice restart: `tools/deploy.sh` is a low-level helper that requires the exact SHA but does not check GitHub CI or approval; the release coordinator is the supported normal path.

(Only re-run step 3 when `proxy/requirements.txt` changes.)

## Notes

- **Read-only proxy.** `proxy/app.py` only ever forwards `GET` to
  `toolhub.wikimedia.org/api/...`. It is not an open proxy and performs no writes.
- **Official writes.** Authenticated create/update/delete flows call
  `/v1/write/*`; the backend validates locally, checks Evolved policy, attaches
  the stored Toolhub OAuth access token, and forwards to official `/api/*`.
  Tokens are never exposed to the SPA.
- **Live endpoints used:** `/api/tools/`, `/api/tools/{name}/`,
  `/api/search/tools/` (faceted), `/api/lists/`, `/api/users/`, `/api/recent/`,
  `/api/auditlogs/`, `/api/crawler/runs/`, `/api/ui/home/`.
- **Pagination:** upstream `next`/`previous` are absolute `toolhub.wikimedia.org`
  URLs; the SPA paginates with `?page=` through the proxy instead of following them.
- **No bundled catalog.** The SPA does not ship a catalog snapshot in `dist/`.
  User-facing reads remain live through the proxy, while the server-side
  `canonical_tool_cache` supports background enrichment and resilience. If the
  local replica is unavailable, views show a clear "Couldn't load the local catalog" message
  rather than presenting the local enrichment cache as canonical.
- **Fonts & privacy.** Typography uses the native Wikimedia/Codex system font stack
  (`styles/tokens.css`); no web font is downloaded, so the app makes no third-party
  font requests at all.
