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
- Document any override-based maintainer note that affected the change plan.

## Updating a Published Pull Request

- Check the default branch's GitHub protection before updating a behind PR. For linear history, rebase or cherry-pick onto the current default branch in an isolated checkout. Check that `git rev-list --merges <default-sha>..HEAD` is empty. Preserve the published tip and get explicit authorization before replacing it with an exact force-with-lease.
- Confirm that `broker submit` reports the published head and that its verified tree matches `git rev-parse HEAD^{tree}` in the candidate checkout. Compare the checked head with GitHub again before asking for exact release approval.

## Useful Commands

- `fast_test`: `npm run test:unit`
- `full_test`: `npm run test:unit && npm run test:e2e`
- `lint`: `npm run lint`

## Primary Entrypoints

- `test`: `tests` (conventional test root)

## Likely Entrypoints

- `tests` (conventional test root)
