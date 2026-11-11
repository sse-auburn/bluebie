# 🫐 BlueBie Yield Analyzer

Official GitHub repo to deploy the Blueberry Yield Analyzer app, to be published on the AU domain.

A web app that detects blueberries in plant photos with a YOLO11l model and counts immature (green) and mature (ripe) berries.
- Analyse one photo or a batch of up to 20.
- Every result is saved to the user's history; recount at any confidence threshold and export as CSV.
- Inference runs on CPU via OpenVINO.
- Users sign in with email and password. Accounts, history and the activity log are stored in MySQL.

```
server.py                   Production entry point (st.App): session-cookie routes, /healthz, model warm-up
app.py                      Sign-in page, session checks, navigation
views/                      Pages: analyze, history, my account, admin dashboard, users, activity log
bluebie/auth.py             Accounts, password hashing, lockout, roles, audit log
bluebie/sessions.py         "Keep me signed in" sessions (HttpOnly cookie)
bluebie/analyses.py         Saved analyses, recounts, CSV export, usage statistics
bluebie/db.py               Database models and connection
bluebie/detection.py        YOLO detection and image helpers
bluebie/monitoring.py       Optional Sentry error reporting
assets/                     Logo and icons (replace to rebrand)
manage.py                   Command-line admin tool (first admin, imports, resets)
models/best.pt              YOLO11l weights
docker-compose.yml          MySQL + app stack (one per environment)
.env.example                Settings template (copy to .env)
deploy/nginx.conf           HTTPS reverse proxy
deploy/backup.sh            Nightly MySQL backup
tests/                      Unit tests (auth, sessions, history) on SQLite
.github/workflows/          CI (tests + full-stack check) and auto-deploy
```

---

## Accounts and roles

| | User | Admin |
|---|:-:|:-:|
| Analyse one or many images; download counts (CSV) and annotated images (ZIP) | ✅ | ✅ |
| History of own analyses: recount, preview, export, delete | ✅ | ✅ |
| Change own password; sign out other devices | ✅ | ✅ |
| History of **all** users' analyses | | ✅ |
| Dashboard: analyses and sign-ins per day, active users, top users | | ✅ |
| Create accounts (generated or chosen temporary password) | | ✅ |
| Edit email, name, role; activate or deactivate | | ✅ |
| Reset passwords, unlock locked accounts, end a user's sessions, delete accounts | | ✅ |
| Activity log (sign-ins, failures, analyses, admin actions) and CSV export | | ✅ |

**Security behaviour**
- Passwords are hashed with Argon2 and never stored or logged in plain text.
- Passwords need at least 10 characters, mixing letters with numbers or symbols.
- New accounts and password resets get a temporary password, which must be changed at the first sign-in.
- After 5 wrong passwords the account locks for 15 minutes. An admin can unlock it sooner.
- The account is re-checked on every click:
  - Deactivating a user or resetting their password signs them out immediately.
  - Role changes take effect immediately.
- Sign-in survives page refreshes and new tabs. It uses an **HttpOnly, SameSite=Lax cookie**, which page scripts cannot read, and the database stores only a SHA-256 hash of the cookie token.
  - **Without "Keep me signed in":** the session ends when the browser closes, after 60 minutes of inactivity (`SESSION_IDLE_MINUTES`), or after 12 hours at most.
  - **With "Keep me signed in":** the session lasts 30 days (`REMEMBER_DAYS`).
  - Signing out, a password change, a password reset, deactivation or deletion all invalidate the sessions immediately.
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
streamlit run server.py
```

- The app reads `.env` automatically when run outside Docker.
- `streamlit run app.py` also works for quick UI checks, but without the session-cookie routes (refreshing the page signs you out) and without `/healthz`.

### Tests

```bash
pytest -q tests     # auth, sessions and history rules, against a throwaway SQLite database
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

APP_VERSION=$(git describe --tags --always) docker compose up -d --build --wait
docker compose exec app python manage.py create-admin --email you@auburn.edu --name "Your Name"
curl -s http://127.0.0.1:8501/healthz    # {"status":"ok","database":"ok","model":"OpenVINO",...}
```

- The first build takes several minutes, because it also converts the model to OpenVINO (about 2× faster on CPU, with identical detections).
- `APP_VERSION` is shown in the footer, on the dashboard and by `/healthz`, so you can always tell which commit is live.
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

### 2.4 Nightly backups (with off-site copies)

```bash
crontab -e
# add:
15 2 * * *  cd /opt/bluebie-production && ./deploy/backup.sh >> backups/backup.log 2>&1
```

- **Local copies:** `backups/`, kept for 14 days (`KEEP_DAYS`).
- **Off-site copies:** a backup on the same server is lost along with the server, so also copy each backup somewhere else.
  1. Install rclone: `sudo apt install rclone`.
  2. Run `rclone config` and connect OneDrive, Google Drive, Box, S3, or an SFTP server.
  3. Set `RCLONE_REMOTE` in `.env`, e.g. `RCLONE_REMOTE=onedrive:bluebie-backups/production`.
  4. Off-site copies are kept for 90 days.
- **Alert if backups stop:** create a free check at [healthchecks.io](https://healthchecks.io) with a daily schedule, and put its ping URL in `BACKUP_PING_URL`. The script pings it after every successful backup and reports failures. If a night is missed, you get an email.
- **Failure handling:** a failed or empty dump is deleted, never kept as a "backup".
- **Restore:** the restore command is at the bottom of `deploy/backup.sh`. Test a restore on staging once.

### 2.5 Monitoring

- **Uptime:** add an HTTP monitor in [UptimeRobot](https://uptimerobot.com) or [Better Stack](https://betterstack.com) (both have free tiers) for `https://YOUR.HOSTNAME/healthz`, checking every 5 minutes.
  - It returns **200** only when the database answers and the model is loaded, and **503** otherwise. So you also hear about database outages, not just a dead web server.
  - Add one monitor per environment.
- **Errors:** create a free project at [sentry.io](https://sentry.io) (platform: Python) and set `SENTRY_DSN` in `.env`.
  - Crashes and logged errors then arrive by email with the stack trace, tagged with the environment and version.
  - Note: log messages can include account emails.
- **Container health:** `docker compose ps` shows `healthy` or `unhealthy`, using the same `/healthz` check.

### 2.6 Branding

To change the look:
- **Logo and icon:** replace `assets/logo.svg` (wide logo), `assets/icon.svg` (square icon) and `assets/icon.png` (browser tab icon, 256×256).
- **Colors:** change `primaryColor` in `.streamlit/config.toml`, under both `[theme.light]` and `[theme.dark]`. Keep white button text readable (contrast of at least 4.5:1).
- **Footer and contact:** set `ORG_NAME` and `CONTACT_EMAIL` in `.env`. These fill the footer and the "Request access" link.

### 2.7 Operations

| Task | Command (in the stack folder) |
|---|---|
| Manual deploy | `git pull && APP_VERSION=$(git describe --tags --always) docker compose up -d --build --wait` |
| Logs | `docker compose logs -f --tail=200 app` |
| Health | `curl -s http://127.0.0.1:8501/healthz` |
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
1. Lint, plus the unit tests.
2. Builds and starts the full MySQL + app stack with Docker Compose, including the OpenVINO model export.
3. Checks `/healthz` (database and model), creates an admin through `manage.py`, and reads it back.

### Auto-deploy (`.github/workflows/deploy.yml`)

After CI passes on a push, it SSHes into the right server, then runs `git pull` and `docker compose up -d --build`. It's off until you set it up:

1. On each server, create a deploy key. The deploy user must be in the `docker` group and own the stack folder.
   ```bash
   ssh-keygen -t ed25519 -f deploy_key -N ""
   cat deploy_key.pub >> ~/.ssh/authorized_keys
   ```
2. In GitHub, go to Settings → Environments and create **staging** and **production**. Give each these secrets:
   - `SSH_HOST`, `SSH_USER`, `DEPLOY_PATH` (e.g. `/opt/bluebie-production`)
   - `SSH_PRIVATE_KEY` (the contents of `deploy_key`)
   - `SSH_KNOWN_HOSTS` (the output of `ssh-keyscan YOUR.SERVER`)
3. Optional: on **production**, add Required reviewers so every release needs approval.
4. Under Settings → Secrets and variables → Actions → Variables, add `DEPLOY_ENABLED` = `true`.

### Branch protection (recommended)

Under Settings → Branches, add rules for both `master` and `staging`:
- Require a pull request before merging.
- Require status checks **test** and **integration** to pass.

Dependabot sends monthly update PRs to `staging`.

Never commit `.env`, backups or user spreadsheets. `.gitignore` already excludes them.
