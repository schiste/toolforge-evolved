---
name: repo-onboarding
description: Use when starting work in an unfamiliar repository, when the task asks for repo overview, setup, architecture, entrypoints, test commands, or where to begin. Skip for narrow file-scoped edits once the relevant paths are already known.
---

# Repo Onboarding: toolhub-evolved

## When to Use

- Load this skill first when the repository is unfamiliar or the request is broad.
- Recommended when: first task in repo, repo overview, setup or run instructions, architecture or entrypoints, where should I start, broad debugging or feature-localization request.
- Skip when: known file-scoped edit, follow-up inside already identified area, task already localized to concrete files.
- Use `.codex/skills/aethyme/SKILL.md` or `.claude/skills/aethyme/SKILL.md` for Aethyme's short operating contract after orientation; load its `references/` files only when needed.

## Repo Identity

- Kind: `repository`
- Languages: `python, typescript`
- Package manager: `python`
- Key manifests: `package.json, pyproject.toml`

## Workspaces

- `.` (primary; python; manifest `pyproject.toml`; high confidence)
- `.` (supporting; npm; manifest `package.json`; high confidence)

## Start Here

- `install`: `npm ci`
- `fast_test`: `npm run test:unit`
- `full_test`: `npm run test:unit && npm run test:e2e`
- `lint`: `npm run lint`

## Supporting Commands

- `npm ci` (install; high confidence from `manual-override`)
- `npm run test:unit` (fast_test; high confidence from `manual-override`)
- `npm run test:unit && npm run test:e2e` (full_test; high confidence from `manual-override`)
- `npm run lint` (lint; high confidence from `manual-override`)

## Entrypoints

- `test`: `tests` (conventional test root; medium confidence)

## Additional Entrypoints

- `tests` (directory; role=test; conventional test root; medium confidence)

## Repo Map

- `.github` (automation; automation and CI configuration; high confidence)
- `docs` (docs; documentation area; high confidence)
- `tests` (tests; conventional test directory; high confidence)
- `tools` (tooling; developer tooling or scripts; high confidence)

## Aethyme Recipes

- `aethyme explore --repo "$PWD" --request "<task>" --format answer-json`
  Purpose: Broad repository orientation for a user request
- `aethyme repo inspect "$PWD" --mode brief --json-output`
  Purpose: Quick deterministic repo summary
- `aethyme graph callers "$PWD" "<symbol-or-file>" --json-output`
  Purpose: Trace likely impact before editing

## Generated and Dangerous Paths

- Generated/vendor `.aethyme/generated`: tracked generated or vendored surface; verify ownership before editing
- Sensitive `.aethyme/gates.toml`: repository validation policy; changes affect every broker submission
- Sensitive `.github/workflows`: repository automation; changes can affect publication or shared CI

## Maintainer Notes

- JavaScript unit tests run with `npm run test:unit`; full JavaScript validation runs unit tests and browser E2E with `npm run test:unit && npm run test:e2e`.
- The separate Python proxy suite is `uv run --no-project --with-requirements proxy/requirements.txt --with pytest --python 3.11 env PYTHONPATH=proxy pytest tests/proxy -q`.
- For local committed-graph verification, use a checksum-verified Aethyme router and engine matching `.aethyme/engine-version`. If the pinned router rejects the active broker database schema, set `AETHYME_BROKER_DB` to a new disposable database for graph commands only. Keep the current broker runtime and database for session operations, and review the refresh plan against the final source commit before applying its exact digest.

## Freshness

- Source digest: `fc00db33dec17465f454f5a58376c35cf3693710358c3d792f2c25a18d002252`
- Tracked source files: `1976`
- Overrides applied: `True`
- Sections generated: `repo, workspaces, primary_workspace, commands, areas, entrypoints, caution_zones, generated_paths, dangerous_paths, navigation_recipes, summon, freshness`
