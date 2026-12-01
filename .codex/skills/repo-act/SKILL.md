---
name: repo-act
description: Use after repo-onboarding or Explore when moving from orientation into execution planning, debugging checklists, and validation steps. Skip when only broad repo orientation is needed.
---

# Repo Act: toolhub-evolved

## When to Use

- Load this after repo-onboarding when the next step is execution or validation planning.
- Skip it for broad repo overview questions with no action plan yet.

## Debugging Checklist

- Load repo-onboarding first if the repository or area is unfamiliar.
- Run Aethyme Explore on the user task before broad manual search.
- Verify answer candidates before concluding when trust_policy is not answer-safe.
- Identify the nearest fast test or validation command before editing.
- Inspect caution zones before changing generated or vendored areas.

## Validation Checklist

- Run the fastest relevant test command first.
- Check likely entrypoints and impacted callers before finishing.
- Re-run lint/build only after the focused validation passes.
- Before broker verification, run `npx --yes cspell@10.0.1 --no-progress` with the changed `proxy/**/*.py` paths as arguments. Ruff does not check spelling.
- If local broker JavaScript checks differ from hosted CI, compare the `node` version in `npm version --json` inside the broker session with `node-version` in `.github/workflows/ci.yml`. If they differ, select an installed Node release matching the CI major and rerun `aethyme broker advanced exec --session <id> --non-interactive --timeout 3600 -- volta run --node <release> aethyme broker submit --session <id>`.
- Document any override-based maintainer note that affected the change plan.

## Useful Commands

- `fast_test`: `npm run test:unit`
- `full_test`: `npm run test:unit && npm run test:e2e`
- `lint`: `npm run lint`

## Primary Entrypoints

- `test`: `tests` (conventional test root)

## Likely Entrypoints

- `tests` (conventional test root)
