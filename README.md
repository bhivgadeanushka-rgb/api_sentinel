# API Sentinel

**API Sentinel** is a lightweight API Monitoring & Failure Detection System built with **FastAPI**, **httpx**, **psycopg 3**, **Neon PostgreSQL**, **scikit-learn (Isolation Forest)**, and a plain **HTML/CSS/JS + Chart.js** dashboard.

It monitors registered HTTP/HTTPS endpoints on a schedule, detects downtime and unusual latency, tracks incidents without duplicates, and visualizes everything on a mobile-friendly web dashboard.

---

## Features

- **Scheduled async health checks** with fault isolation (one bad monitor never stops the scheduler).
- **Failure rules**: Fails on timeout, connection error, unexpected HTTP status code, or high latency.
- **Incident state machine**:
  - Opens an incident after **3 consecutive failures**.
  - Closes it after **2 consecutive successes**.
  - Never opens duplicate active incidents (enforced in code and by a PostgreSQL partial unique index).
- **Latency anomaly detection**: Uses `IsolationForest` trained on past **successful** latencies, **strictly excluding** the latest value being tested. Reports `"not enough data"` until 30 past successful checks exist.
- **Security**:
  - `POST` and `DELETE` endpoints require the `x-api-key` header (constant-time comparison).
  - SSRF protection allows only `http`/`https`, blocks private/loopback/link-local/multicast/reserved/CGNAT IPs (IPv4 & IPv6), and validates resolved IPs on the initial request **and every redirect hop** (max 5 hops).
  - Narrow exception allows only this app's own `/flaky` endpoint on the initial request (never via redirect).
  - Dashboard renders all dynamic text safely with `textContent` (no unsafe `innerHTML`).
  - `/health` is independent of the database so cloud health checks stay reliable.
- **Built-in `/flaky` demo switch**: Protected `POST /flaky/mode` lets you toggle between `auto`, `ok`, `fail`, and `slow` during live demos.

---

## Project Structure

```text
api-sentinel/
├── app/
│   ├── main.py         # FastAPI app, startup/shutdown lifespan, static serving
│   ├── config.py       # Environment variable configuration
│   ├── db.py           # psycopg 3 helper & PostgreSQL schema
│   ├── security.py     # API key verification & SSRF protection
│   ├── checker.py      # Async httpx checker with manual redirect validation
│   ├── detector.py     # Incident state machine & Isolation Forest detector
│   ├── scheduler.py    # Fault-isolated background asyncio scheduler
│   └── routes.py       # REST API routes, /health, /flaky & /flaky/mode
├── static/
│   ├── index.html      # Dashboard UI (fixed Chart.js 4.4.7 CDN)
│   ├── app.js          # Auto-refresh (10s), Chart.js, safe DOM rendering
│   └── style.css       # Responsive dark-slate theme
├── tests/              # pytest unit & API tests
├── render.yaml         # Render free web service blueprint
├── requirements.txt
├── .env.example
└── .gitignore
```

---

## Database Schema (Neon PostgreSQL)

- `monitors(id, name, url, interval_s, expected_status, timeout_s, max_latency_ms, created_at)`
- `checks(id, monitor_id FK CASCADE, checked_at, status_code, latency_ms, ok, error)`
  - Index: `idx_checks_monitor_checked_at ON checks (monitor_id, checked_at DESC)`
- `incidents(id, monitor_id FK CASCADE, started_at, ended_at, reason)`
  - Unique partial index: `idx_incidents_one_open_per_monitor ON incidents (monitor_id) WHERE ended_at IS NULL`

---

## Local Setup (Fresh Clone)

### 1. Clone and create virtual environment

```bash
git clone <your-repo-url>
cd <your-repo-folder>
python -m venv .venv
```

Activate it:
- **Windows (PowerShell)**: `.\.venv\Scripts\Activate.ps1`
- **macOS / Linux**: `source .venv/bin/activate`

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. Configure environment variables

Copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

Edit `.env` and fill in:
- `DATABASE_URL` — your Neon PostgreSQL connection string (`postgresql://...?sslmode=require`)
- `API_KEY` — generate a strong random key with:
  ```bash
  python -c "import secrets; print(secrets.token_urlsafe(32))"
  ```
- `SELF_BASE_URL` — `http://127.0.0.1:8000` (for local demos)

### 4. Run the server

```bash
uvicorn app.main:app --reload --port 8000
```

Open **http://127.0.0.1:8000** in your browser. Paste your `API_KEY` into the top bar to add/delete monitors or toggle `/flaky`.

### 5. Run tests

```bash
pytest -v
```

---

## API Endpoints

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/health` | No | Liveness check (independent of DB) |
| `GET` | `/monitors` | No | List monitors with latest status |
| `POST` | `/monitors` | `x-api-key` | Register a new monitor (`interval_s >= 10`) |
| `DELETE` | `/monitors/{id}` | `x-api-key` | Delete a monitor (cascades checks & incidents) |
| `GET` | `/monitors/{id}/checks` | No | Recent checks (`?limit=100`) |
| `GET` | `/monitors/{id}/anomaly` | No | Isolation Forest latency anomaly status |
| `GET` | `/incidents` | No | Incident history (open + resolved) |
| `GET` | `/flaky` | No | Demo endpoint (auto cycle or switched mode) |
| `GET` | `/flaky/mode` | No | Read current `/flaky` mode |
| `POST` | `/flaky/mode` | `x-api-key` | Set `/flaky` mode (`auto`, `ok`, `fail`, `slow`) |

---

## Deploy to Render (Free Tier)

1. Create a free PostgreSQL project on [Neon](https://neon.tech) and copy the connection string.
2. Push this repository to GitHub (make sure `.env` is ignored and never committed).
3. On [Render](https://render.com), click **New +** -> **Web Service** (or **Blueprint** to read `render.yaml`).
4. Settings for a single free Python web service:
   - **Plan**: Free
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
   - **Health Check Path**: `/health`
5. Add environment variables in Render:
   - `DATABASE_URL` = your Neon connection string
   - `API_KEY` = a strong random secret (keep a copy to paste into the dashboard)
   - `ENABLE_SCHEDULER` = `true`
   - `SCHEDULER_TICK_SECONDS` = `2`
   - `PYTHON_VERSION` = `3.12.5`
6. Render automatically provides `RENDER_EXTERNAL_URL`, so API Sentinel allows monitoring its own `https://<your-service>.onrender.com/flaky` endpoint automatically.

> **Free-tier note**: Render's free web service sleeps after inactivity. Opening the dashboard wakes it up and restarts the scheduler. Neon free tier may also cold-start briefly on the first DB query, which is why `/health` stays independent of the DB.

---

d` and orders by newest `checked_at` (latest status, latency chart, incident window, anomaly history). That composite index makes those lookups fast without scanning the whole `checks` table.
