# 🫐 Blueberry Yield Analyzer

Official GitHub repo to deploy the Blueberry Yield Analyzer app, to be published on the AU domain.

A Streamlit web app that detects blueberries in a plant photo with a YOLO11l model and counts immature (green) and mature (ripe) berries. Inference runs on CPU. Access is limited to the usernames/emails listed in `users.xlsx`.

```
app.py                     Streamlit application
models/best.pt             YOLO11l detection weights
users.xlsx                 Allowed users (column "users"), used for local runs
.streamlit/config.toml     Production Streamlit settings
Dockerfile                 Container image (CPU-only PyTorch)
docker-compose.yml         Server deployment
.env.example               Server settings template
deploy/nginx.conf          HTTPS reverse-proxy config
.github/workflows/ci.yml   Lint + Docker build (+ publish to GHCR from main)
```

---

## 1. Running locally

**Requirements:** Python **3.11–3.13** (pandas 3 does not support 3.10), ~3 GB disk.

```powershell
# Windows (PowerShell)
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
pip install torch==2.14.0 torchvision==0.29.0 --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
streamlit run app.py
```

```bash
# macOS / Linux
python3.12 -m venv .venv
source .venv/bin/activate
pip install torch==2.14.0 torchvision==0.29.0 --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
streamlit run app.py
```

Open http://localhost:8501 and sign in with an email listed in `users.xlsx`.

Installing CPU-only PyTorch first avoids downloading the multi-GB CUDA build.

### Running the production container locally

With Docker Desktop running:

```bash
mkdir data && cp users.xlsx data/      # Windows: mkdir data; copy users.xlsx data\
cp .env.example .env                   # Windows: copy .env.example .env
docker compose up --build
```

Then open http://localhost:8501.

---

## 2. Deploying to a server

These steps were written for an Ubuntu/Debian Linux server with at least 4 GB RAM (8 GB recommended) and 2+ CPU cores.

### 2.1 One-time setup

```bash
# Docker Engine + compose plugin
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER      # log out and back in afterwards

# nginx + certbot (skip certbot if campus IT provides the certificate)
sudo apt install -y nginx certbot python3-certbot-nginx

# Get the code
sudo mkdir -p /opt/bluebie && sudo chown $USER /opt/bluebie
git clone https://github.com/Ag-CyPhER/BlueBie-Yield-App.git /opt/bluebie
cd /opt/bluebie

# Configuration
cp .env.example .env               # edit as needed
mkdir -p data
# Copy the user list onto the server (from your PC):
#   scp users.xlsx you@server:/opt/bluebie/data/users.xlsx
```

### 2.2 Start the app

```bash
docker compose up -d --build
docker compose ps                  # STATUS should become "healthy"
curl http://127.0.0.1:8501/_stcore/health   # -> ok
```

The container restarts automatically after crashes and reboots (`restart: unless-stopped`). It listens only on `127.0.0.1`, so it is not reachable from outside until nginx is configured.

### 2.3 HTTPS with nginx

1. Ask IT to point the DNS name (e.g. `yield.<something>.auburn.edu`) at the server, and to open ports **80** and **443**.
2. Install the proxy config:
   ```bash
   sudo cp deploy/nginx.conf /etc/nginx/sites-available/bluebie
   sudo sed -i 's/yield.example.auburn.edu/YOUR.HOSTNAME/g' /etc/nginx/sites-available/bluebie
   sudo ln -s /etc/nginx/sites-available/bluebie /etc/nginx/sites-enabled/
   ```
3. Get a certificate. With Let's Encrypt, comment out the `listen 443` server block first, reload nginx, then run:
   ```bash
   sudo certbot --nginx -d YOUR.HOSTNAME
   ```
   If campus IT supplies a certificate instead, set `ssl_certificate` and `ssl_certificate_key` to their files.
4. Apply the config: `sudo nginx -t && sudo systemctl reload nginx`

nginx must pass the WebSocket upgrade headers (already in the config), otherwise the page loads but stays on "Connecting…".

### 2.4 Day-to-day operations

| Task | Command (in `/opt/bluebie`) |
|---|---|
| Add or remove users | Edit `data/users.xlsx`. No restart needed; changes apply at the next sign-in. |
| Deploy a new version | `git pull && docker compose up -d --build` |
| View logs | `docker compose logs -f --tail=200` |
| Restart | `docker compose restart` |
| Stop | `docker compose down` |
| Free disk from old images | `docker image prune -f` |

**Using the prebuilt image instead of building on the server:** CI publishes `ghcr.io/ag-cypher/bluebie-yield-app:latest` on every push to `main`. To use it, replace `build: .` in `docker-compose.yml` with `image: ghcr.io/ag-cypher/bluebie-yield-app:latest`. Then deploy with `docker compose pull && docker compose up -d`. If the package is private, run `docker login ghcr.io` first.

### 2.5 Performance notes

- Only one image is analysed at a time; other users see "waiting for your turn". The model already uses every CPU core, so running analyses in parallel would only slow them all down.
- To make CPU inference 2–3× faster, export an OpenVINO model once (`pip install openvino` first). The app uses it automatically if `models/best_openvino_model/` exists.
  ```python
  from ultralytics import YOLO
  YOLO("models/best.pt").export(format="openvino", imgsz=640)
  ```
  Then add `openvino` to `requirements.txt` and rebuild.

---

## 3. GitHub workflow

- `main` is what runs on the server. Make changes on a branch and open a pull request.
- **CI** (`.github/workflows/ci.yml`):
  - On every PR it checks `app.py` for errors, builds the Docker image, and confirms the container starts and passes its health check.
  - On merge to `main` it publishes the image to GitHub Container Registry.
- **Dependabot** opens monthly PRs for dependency and GitHub Actions updates.
- Recommended repo settings (Settings → Branches → add rule for `main`):
  - Require a pull request before merging.
  - Require the **CI** status checks to pass.

Never commit `.env` or server data; both are already in `.gitignore`.
