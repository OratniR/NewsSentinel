# NewsSentinel

Automated market intelligence system for Raspberry Pi.

## Features
- **Smart Monitoring**: Filters news using NVIDIA's OpenAI-compatible AI API (`nvidia/nemotron-3.5-lightning-30b-a3b`) based on your specific hypothesis.
- **Incremental Updates**: Fetches and analyzes only articles published since each monitor's last run (or the last 24 hours on the first run).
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
   Create a `.env` file to configure keys and **Ports**:
   ```env
   APP_PORT=8090  # Optional (defaults to 8080)
   NVIDIA_API_KEY=your_nvidia_api_key
   SLACK_WEBHOOK_URL=your_slack_webhook_url  # Optional; can also be set in Settings UI
   ```
   Or edit `docker-compose.yml` directly.

4. **Run with Docker Compose**:
   ```bash
   docker compose up -d --build
   ```

5. **Access**:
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

## Architecture
- **Framework**: NiceGUI (FastAPI + Vue)
- **Database**: SQLite (Async via SQLModel + aiosqlite)
- **Scheduler**: APScheduler (hourly check interval)
- **News Source**: Google News RSS (incremental since last run)
- **AI**: NVIDIA OpenAI-compatible API (`nvidia/nemotron-3.5-lightning-30b-a3b`)
