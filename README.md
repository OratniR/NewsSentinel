# NewsSentinel

Automated market intelligence system for Raspberry Pi.

## Features
- **Smart Monitoring**: Filters news using NVIDIA's OpenAI-compatible AI API (`nvidia/nemotron-3.5-lightning-30b-a3b`) based on your specific hypothesis.
- **Incremental Updates**: Fetches and analyzes only articles published since each monitor's last run (or the last 24 hours on the first run).
- **Observability & Online Evaluation (`/logs`)**: Persists every monitor run funnel and every fetched/analyzed article (including non-notified and skipped articles), exposes LLM reasoning, thinking traces (`reasoning_content`), and reconstructed prompts, and collects 1-click human ground-truth feedback (TP/FP/TN/FN, optional expected score, and ideal reasoning).
- **Privacy First**: Runs locally on your device.
- **Dashboard**: Simple web UI to manage monitors and view status.
- **Notifications**: Slack integration for high-relevance alerts.

## Deployment (Docker)

This project is optimized for Raspberry Pi 5 deployment using Docker.

1. **Install Docker** on your Raspberry Pi.
2. **Clone the repository**:
   ```bash
   git clone https://github.com/OratniR/NewsSentinel.git
   cd NewsSentinel
   ```
3. **Configure Environment**:
   Create a `.env` file to configure keys, logging, and **Ports**:
   ```env
   APP_PORT=8090  # Optional (defaults to 8080)
   LOG_LEVEL=INFO  # Optional (INFO default; set DEBUG to log every fetched article and raw parse excerpts)
   NVIDIA_API_KEY=your_nvidia_api_key
   SLACK_WEBHOOK_URL=your_slack_webhook_url  # Optional; can also be set in Settings UI
   ```
   Or edit `docker-compose.yml` directly.

4. **Run with Docker Compose**:
   ```bash
   docker compose up -d --build
   ```

5. **Inspect Logs**:
   ```bash
   docker compose logs -f news-sentinel
   ```
   > **Note on `LOG_LEVEL=DEBUG`**: Setting `LOG_LEVEL=DEBUG` prints every fetched RSS article (title, published time, source, link) and invalid raw LLM response excerpts. While news articles are public data, `DEBUG` increases log volume noticeably.

6. **Access**:
   Open `http://<raspberry-pi-ip>:<APP_PORT>` (default port `8080`).

## Setup (Local Development)

1. **Install Dependencies**
   ```bash
   pip install -e .
   # Or with dev tools (pytest, ruff, mypy):
   pip install -e ".[dev]"
   ```

2. **Configure Environment**
   Create a `.env` file in the project root (loaded automatically via `python-dotenv`):
   ```env
   NVIDIA_API_KEY=your_nvidia_api_key
   LOG_LEVEL=INFO
   ```

3. **Run the App**
   ```bash
   python -m src.main
   ```
   Access the dashboard at `http://localhost:8080` (override with `PORT=<port>`).

4. **Configure via Dashboard**
   - Go to **Settings** (`/settings`) in the dashboard.
   - **NVIDIA API Key**: Leave blank if `NVIDIA_API_KEY` is already set in `.env` (recommended), or enter it directly in Settings.
   - **NVIDIA Model**: Defaults to `nvidia/nemotron-3.5-lightning-30b-a3b`.
   - **Slack Webhook URL**: Enter your webhook URL and use **Test Slack Webhook** to verify delivery.

## Observability, Logging & Online Evaluation

- **Logs & Online Eval UI (`/logs`)**:
  - **Traces & Online Eval tab**: Filter all fetched/analyzed articles by monitor, LLM decision (`Model: Notify` / `Model: Filter`), Slack delivery status, skipped reason (`older` / `duplicate` / `cap`), error status, or feedback state. Expand any analyzed trace to inspect the reconstructed prompt, thinking trace (`reasoning_content`), and raw LLM response.
  - **Online Feedback**: Rate analyzed articles with 1-click buttons keyed to the LLM's own decision (`model_notify`, independent of Slack delivery success). Optionally enter an expected score (`0–10`), ideal 1-sentence reasoning, and notes; live KPI cards display Precision, Recall, F1, Parse Errors, and Score MAE (with explicit scored sample count `n`).
  - **Monitor Runs tab**: Inspect per-run RSS queries and funnel counts (`fetched → fresh → analyzed → Slack sent`) and jump straight to the traces of any run.
- **Terminal DB Inspection**:
  ```bash
  python debug_db.py
  ```
- **Operational Notes**:
  - **Timezones**: All timestamps (`published_at`, `started_at`, `since_at`, `created_at`, `feedback_at`) are normalized and stored in UTC, and converted to the server's local timezone for UI display.
  - **Legacy `NotificationLog`**: Rows recorded prior to trace logging have no corresponding `AnalysisTrace` and are not shown on `/logs`.
  - **Low-score article deduplication**: Only notification-eligible articles are inserted into `NotificationLog`; routine hourly runs skip previously seen low-score articles via `Monitor.last_run_at`, whereas manually resetting `last_run_at` allows re-evaluating them (e.g., after prompt changes) at the cost of additional LLM calls.
  - **Failed run recovery**: `since_at` is always computed from `Monitor.last_run_at` (not `MonitorRun.started_at`). Failed runs do not advance `last_run_at`, so missed articles are automatically recovered on the next run. Orphaned `running` runs left by a crash are automatically marked `failed` on startup.

## Architecture
- **Framework**: NiceGUI (FastAPI + Vue)
- **Database**: SQLite (Async via SQLModel + aiosqlite, with `PRAGMA foreign_keys=ON` enforced per connection)
- **Scheduler**: APScheduler (hourly check interval)
- **News Source**: Google News RSS (incremental since last run)
- **AI**: NVIDIA OpenAI-compatible API (`nvidia/nemotron-3.5-lightning-30b-a3b`) with versioned prompt templates (`PromptVersion` + `Setting["active_prompt_version_id"]`)
