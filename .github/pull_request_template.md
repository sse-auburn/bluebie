## What changed

<!-- One or two sentences. Link an issue if there is one. -->

## How to test

<!-- Steps a reviewer can follow locally or on the staging server. -->

## Checklist

- [ ] Base branch is correct: `staging` for normal work, `master` only for a release (`staging` → `master`) or a hotfix
- [ ] `pytest -q tests` passes locally
- [ ] Tried it in the running app (locally or on staging)
- [ ] Database change? Migration is described below and was run on staging first
- [ ] No secrets, `.env`, backups or user data committed

See [CONTRIBUTING.md](../CONTRIBUTING.md) for the branch workflow and merge methods.
