# 🫐 Blueberry Yield Analyzer

Official GitHub repo to deploy the Blueberry Yield Analyzer app, to be published on the AU domain.

A Streamlit web app that detects blueberries in a plant photo with a YOLO11l model and counts immature (green) and mature (ripe) berries. Inference runs on CPU. Users sign in with email and password, and accounts are stored in MySQL.

```
app.py                      Entry point: sign-in, session checks, navigation
views/                      Pages: analysis, my account, admin users, activity log
bluebie/auth.py             Accounts, password hashing, lockout, roles, audit log
bluebie/db.py               Database models and connection
bluebie/detection.py        YOLO detection and image helpers
manage.py                   Command-line admin tool (first admin, imports, resets)
models/best.pt              YOLO11l weights
docker-compose.yml          MySQL + app stack (one per environment)
.env.example                Settings template (copy to .env)
deploy/nginx.conf           HTTPS reverse proxy
deploy/backup.sh            Nightly MySQL backup
tests/                      Unit tests for the auth rules
.github/workflows/          CI (tests + full-stack check) and auto-deploy
```

---

## Accounts and roles

| | User | Admin |
|---|:-:|:-:|
| Analyse images, download results | ✅ | ✅ |
| Change own password | ✅ | ✅ |
| Create accounts (generated or chosen temporary password) | | ✅ |
| Edit email, name, role; activate or deactivate | | ✅ |
| Reset passwords, unlock locked accounts, delete accounts | | ✅ |
| Activity log (sign-ins, failures, analyses, admin actions) and CSV export | | ✅ |

**Security behaviour**
- Passwords are hashed with Argon2 and never stored or logged in plain text.
- Passwords need at least 10 characters, mixing letters with numbers or symbols.
- New accounts and password resets get a temporary password, which must be changed at the first sign-in.
- After 5 wrong passwords the account locks for 15 minutes. An admin can unlock it sooner.
- The account is re-checked on every click:
  - Deactivating a user or resetting their password signs them out immediately.
  - Role changes take effect immediately.
- Sessions end after 60 minutes of inactivity (`SESSION_IDLE_MINUTES`). Refreshing the browser tab also requires signing in again; this is how Streamlit sessions work.
- The last active admin cannot be demoted, deactivated or deleted. Admins cannot remove their own admin access.

---

## Branches and environments

| Branch | Runs on | What it is |
|---|---|---|
| **`staging`** | Testing server | Changes are merged here first and checked on the testing server. |
| **`master`** | Production server | What real users use. Only receives tested changes from `staging` (or urgent hotfixes). |

**How changes flow**
1. Create a work branch from `staging` (e.g. `feature/export-csv`).
2. Open a pull request into `staging`. CI must pass. Use **Squash and merge**.
3. Check the change on the testing server.
4. To release, open a PR from `staging` into `master`. Merge it with **Create a merge commit**.

Nobody pushes directly to `staging` or `master`. Each environment has its own database, so test accounts on staging never touch production data.

👉 **Read [CONTRIBUTING.md](CONTRIBUTING.md) before you start.** It has step-by-step commands for features, releases, hotfixes, rollbacks, database changes and Dependabot PRs.

---

## 1. Running locally

**Requirements:** Docker Desktop. For running outside Docker you also need Python 3.11–3.13 (pandas 3 does not support 3.10).

### Option A: everything in Docker (closest to the servers)

```bash
cp .env.example .env        # then set the two MYSQL_* passwords
docker compose up -d --build --wait
docker compose exec app python manage.py create-admin --email you@example.com --name "Your Name"
```

Open http://localhost:8501 and sign in.

### Option B: app in a virtualenv, MySQL in Docker (fastest for code changes)

```powershell
copy .env.example .env      # set the passwords; DB_HOST=127.0.0.1 is already set
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d db --wait

py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
pip install torch==2.14.0 torchvision==0.29.0 --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt -r requirements-dev.txt

python manage.py create-admin --email you@example.com
streamlit run app.py
```

The app reads `.env` automatically when run outside Docker.

### Tests

```bash
pytest -q tests     # auth rules, against a throwaway SQLite database
```

---

## 2. Server setup (once per server)

These steps are for Ubuntu/Debian with at least 4 GB RAM (8 GB recommended) and 2+ CPU cores. Staging and production can be two servers, or one server running both stacks (use different folders, `COMPOSE_PROJECT_NAME` and `APP_PORT`).

```bash
# Docker Engine + compose plugin
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER          # log out and back in

# nginx + certbot (skip certbot if campus IT provides the certificate)
sudo apt install -y nginx certbot python3-certbot-nginx
```

### 2.1 Deploy the stack

Production example (for staging, use `staging` / `bluebie-staging` / port `8502`):

```bash
sudo mkdir -p /opt/bluebie-production && sudo chown $USER /opt/bluebie-production
git clone -b master https://github.com/sse-auburn/bluebie.git /opt/bluebie-production
cd /opt/bluebie-production

cp .env.example .env
nano .env
#   COMPOSE_PROJECT_NAME=bluebie-production
#   APP_ENV=production
#   APP_PORT=8501
#   MYSQL_ROOT_PASSWORD / MYSQL_PASSWORD: generate each with `openssl rand -base64 24`
chmod 600 .env

docker compose up -d --build --wait
docker compose exec app python manage.py create-admin --email you@auburn.edu --name "Your Name"
```

- MySQL data lives in a Docker volume, so it survives restarts, rebuilds and redeploys.
- MySQL has no published port; only the app container can reach it.
- **Don't change MySQL passwords in `.env` after the first start.** MySQL keeps the original ones in its data volume.

### 2.2 Move over the existing users

```bash
docker compose cp users.xlsx app:/tmp/users.xlsx
docker compose exec app python manage.py import-users /tmp/users.xlsx > imported.csv
```

This creates a `user` account for each email in the spreadsheet and writes each temporary password to `imported.csv`.
- Send each person their password privately.
- Then delete `imported.csv` (`shred -u imported.csv`).

### 2.3 HTTPS with nginx

1. Ask IT for the DNS names (e.g. `yield.….auburn.edu` and `yield-staging.….auburn.edu`) and to open ports 80 and 443.
2. Install the proxy config, once per environment:
   ```bash
   sudo cp deploy/nginx.conf /etc/nginx/sites-available/bluebie-production
   sudo sed -i 's/yield.example.auburn.edu/YOUR.HOSTNAME/g' /etc/nginx/sites-available/bluebie-production
   # staging copy: also change 127.0.0.1:8501 -> 127.0.0.1:8502
   sudo ln -s /etc/nginx/sites-available/bluebie-production /etc/nginx/sites-enabled/
   ```
3. Get a certificate:
   - With Let's Encrypt, comment out the `listen 443` server block first, reload nginx, then run `sudo certbot --nginx -d YOUR.HOSTNAME`.
   - With a campus IT certificate, set the two `ssl_certificate` lines to its files instead.
4. Apply the config: `sudo nginx -t && sudo systemctl reload nginx`

### 2.4 Nightly backups

```bash
crontab -e
# add:
15 2 * * *  cd /opt/bluebie-production && ./deploy/backup.sh >> backups/backup.log 2>&1
```

- Backups go to `backups/` and are kept for 14 days (`KEEP_DAYS`).
- Copy them off the server regularly.
- The restore command is at the bottom of `deploy/backup.sh`.

### 2.5 Operations

| Task | Command (in the stack folder) |
|---|---|
| Manual deploy | `git pull && docker compose up -d --build --wait` |
| Logs | `docker compose logs -f --tail=200 app` |
| Restart | `docker compose restart app` |
| Locked-out admin | `docker compose exec app python manage.py unlock --email E` |
| Forgotten admin password | `docker compose exec app python manage.py reset-password --email E` |
| List accounts | `docker compose exec app python manage.py list-users` |
| MySQL shell | `docker compose exec db sh -c 'mysql -u root -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"'` |
| Clean old images | `docker image prune -f` |

**Schema changes.** On startup the app creates any missing tables, but it does not alter existing ones. If a future change adds columns, plan a migration (e.g. Alembic). Test it on staging first.

---

## 3. GitHub

### CI (`.github/workflows/ci.yml`)

Runs on every PR and push to `staging` or `master`:
1. Lint, plus the auth unit tests.
2. Builds and starts the full MySQL + app stack with Docker Compose.
3. Checks the health endpoint, creates an admin through `manage.py`, and reads it back.

### Auto-deploy (`.github/workflows/deploy.yml`)

After CI passes on a push, the deploy job runs on a **self-hosted runner on the server**. It does a `git pull` in the stack folder, then `docker compose up -d --build`, then a health check. The server is behind the campus NAT, so the runner connects *out* to GitHub. No inbound SSH or ports are needed. CI itself still runs on GitHub's machines; only the deploy job uses the runner.

| Branch | Environment | Stack folder | App port | nginx |
|---|---|---|---|---|
| `master` | production | `/opt/bluebie-production` | 8501 | 443 |
| `staging` | staging | `/opt/bluebie-staging` | 8502 | 8443 (until it has its own hostname) |

How it is set up (already done on the current server; repeat on a new one):

1. Create a `deploy` user in the `docker` group. It owns both stack folders, with group `deploy` shared with admins (`chmod -R g+rwX`, `.env` mode 640).
2. Install the [Actions runner](https://github.com/actions/runner/releases) in `/home/deploy/actions-runner` as `deploy`:
   ```bash
   # token: gh api -X POST repos/sse-auburn/bluebie/actions/runners/registration-token --jq .token
   ./config.sh --unattended --url https://github.com/sse-auburn/bluebie --token TOKEN \
     --name $(hostname) --labels bluebie-deploy
   sudo ./svc.sh install deploy && sudo ./svc.sh start
   ```
3. In GitHub, go to Settings → Environments and create **staging** and **production**. Give each the variable `DEPLOY_PATH` (e.g. `/opt/bluebie-production`).
4. Optional: on **production**, add Required reviewers so every release needs approval.
5. Under Settings → Secrets and variables → Actions → Variables, add `DEPLOY_ENABLED` = `true`.

The `deploy` user is in the `docker` group, which is root-equivalent on the server. Keep the repo private, and only let trusted people push to `staging` and `master`.

Runner status: `sudo /home/deploy/actions-runner/svc.sh status`, or Settings → Actions → Runners in GitHub.

### Branch protection (recommended)

Under Settings → Branches, add rules for both `master` and `staging`:
- Require a pull request before merging.
- Require status checks **test** and **integration** to pass.

Dependabot sends monthly update PRs to `staging`.

Never commit `.env`, backups or user spreadsheets. `.gitignore` already excludes them.
