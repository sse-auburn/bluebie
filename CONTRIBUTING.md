# Working on this repo

This guide is for everyone who changes the Blueberry Yield Analyzer: how the branches work, when to use which, and how changes get from your laptop to real users.

---

## The two long-lived branches

| Branch | Runs on | Purpose | Who can push to it |
|---|---|---|---|
| **`staging`** | Testing server | Where changes are combined and tried out before users see them. It can be a little rough, and its data may be reset. | Nobody directly. Only merged pull requests. |
| **`master`** | Production server | What real users are using right now. It must always work. | Nobody directly. Only merged pull requests from `staging` (or a hotfix). |

Everything else is a **short-lived work branch**. You create it for one change and delete it after merging.

```
feature/zoom-reset ──┐
fix/login-message ───┼──►  staging  ──(release PR)──►  master
dependabot/... ──────┘     (testing server)            (production server)
```

**Rule of thumb:** new work always starts from `staging` and goes back into `staging`. `master` only ever receives `staging`, except for urgent hotfixes (see below).

---

## Branch names

| Prefix | Use for | Example |
|---|---|---|
| `feature/` | New functionality | `feature/export-csv` |
| `fix/` | Bug fixes that can wait for the next release | `fix/upload-png-alpha` |
| `hotfix/` | Urgent production fixes (branched from `master`) | `hotfix/login-crash` |
| `docs/` | Documentation only | `docs/server-setup` |
| `chore/` | Dependencies, CI, tooling | `chore/bump-streamlit` |

Use lowercase words joined by dashes. One branch should hold one topic.

---

## Day-to-day: making a change

### 1. Start from an up-to-date `staging`

```bash
git switch staging
git pull
git switch -c feature/my-change
```

### 2. Work and commit

Run the app locally (see the README, section 1), make your change, then:

```bash
pytest -q tests                  # must pass
git add <files>
git commit -m "Short summary of what changed"
```

Commit messages: one short summary line in the imperative ("Add CSV export", not "added csv"). Add a blank line and more detail if useful.

### 3. Keep your branch current (if `staging` moved on)

```bash
git fetch origin
git merge origin/staging         # resolve any conflicts, re-run tests
```

### 4. Push and open a pull request into `staging`

```bash
git push -u origin feature/my-change
```

On GitHub, open a pull request with **base: `staging`** ← **compare: `feature/my-change`**. In the description, say what changed and how to test it.

- CI runs automatically. **test** and **integration** must be green.
- Ask a teammate to review if the change touches sign-in, accounts or the database.
- Merge with **"Squash and merge"**, so `staging` gets one tidy commit per change.
- Delete the branch afterwards (GitHub offers a button).

### 5. Check it on the testing server

After the merge, the staging server updates. This is automatic if auto-deploy is on; otherwise someone runs `git pull && docker compose up -d --build` there. Open the staging site and confirm your change works the way a user would use it.

---

## Releasing: `staging` → `master`

Release when `staging` contains changes that have been tested on the testing server and you are happy for users to get them. There's no fixed schedule. Releasing small and often is safer than big and rare.

1. Make sure everything currently on `staging` has been checked on the testing server. Anything unfinished should not be merged into `staging` in the first place.
2. On GitHub, open a pull request with **base: `master`** ← **compare: `staging`**. Title it like `Release 2026-11-20`, and list the included changes in the description.
3. Wait for CI to pass. If the production environment requires approval, a reviewer approves it.
4. Merge with **"Create a merge commit"**. Do **not** use squash or rebase here: those rewrite the commits, so `master` and `staging` would stop sharing history and every later release would show conflicts.
5. Production updates (automatically, or run `git pull && docker compose up -d --build` on the production server). Open the production site and do a quick check: sign in, then analyse one image.

---

## Urgent production fixes (hotfix)

Use this only when production is broken and the fix can't wait for `staging` to be releasable.

```bash
git switch master
git pull
git switch -c hotfix/short-description
# fix, test, commit
git push -u origin hotfix/short-description
```

1. Open a PR into **`master`**, then merge it with **"Create a merge commit"**.
2. **Bring the fix back into `staging` straight away**, otherwise the next release would undo it. Open a PR with base `staging` ← compare `master`, then merge it with a merge commit.

---

## Undoing a bad release

- **Fast:** on GitHub, open the merged release PR and click **Revert**. This creates a PR that undoes it. Merge that PR into `master`, then merge `master` back into `staging` the same way as for a hotfix.
- **Emergency, on the server:** run `git log --oneline` and pick the last good commit. Then run `git checkout <commit>` and `docker compose up -d --build`. Afterwards, fix `master` properly with a revert, then on the server run `git switch master && git pull`.

The database is not rolled back by reverting code. If a release changed the database, restore from a backup (`deploy/backup.sh` has the restore command) only if you really need to, and ask first.

---

## Database changes

The app creates missing tables on startup, but it does not change existing tables. If your change adds or alters columns:

1. Write the migration (SQL or Alembic) as part of your PR, and describe it in the PR.
2. Run it on the **staging** database first and test the app there.
3. Take a backup of production (`./deploy/backup.sh`) before releasing, then run the migration on production as part of the release.

---

## Dependabot pull requests

Dependabot opens monthly PRs into `staging` that update dependencies. Treat them like any other change: CI must pass, merge into `staging`, check the testing server, then they go out with the next release.

`torch`/`torchvision` are updated by hand. Change the version in **both** `requirements.txt` and `Dockerfile`.

---

## Never do

- Push directly to `master` or `staging` (branch protection should block this anyway).
- Force-push (`git push --force`) to `master` or `staging`.
- Squash or rebase when merging `staging` → `master`, or `master` → `staging`.
- Commit `.env`, passwords, database backups or user spreadsheets. `.gitignore` covers them, so don't override it.
- Test with real user accounts on staging. Create test accounts there instead.

---

## Quick reference

| I want to… | Branch from | PR into | Merge method |
|---|---|---|---|
| Add a feature or a non-urgent fix | `staging` | `staging` | Squash and merge |
| Release to users | — | `staging` → `master` | Create a merge commit |
| Fix production urgently | `master` | `master`, then `master` → `staging` | Create a merge commit |
| Undo a release | — | Revert PR into `master`, then `master` → `staging` | Create a merge commit |
