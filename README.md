# NewsSentinel

Automated market intelligence system for Raspberry Pi.

## Features
- **Smart Monitoring**: Filters news using Gemini AI based on your specific hypothesis.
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
   ```bash
   APP_PORT=8090  # Change if 8080 is occupied
   GOOGLE_API_KEY=your_key
   ```
   Or edit `docker-compose.yml` directly.

4. **Run with Docker Compose**:
   ```bash
   docker compose up -d --build
   ```

5. **Access**:
   Open `http://<raspberry-pi-ip>:<APP_PORT>`.

## Setup (Local Development)

1. **Install Dependencies**
   ```bash
   pip install -e .
   ```

2. **Run the App**
   ```bash
   python -m src.main
   ```
   Access the dashboard at `http://localhost:8080`.

3. **Configure**
   - Go to "Settings" in the dashboard.
   - **Option A (Simplest)**: Enter your **Gemini API Key**.
   - **Option B (OAuth)**:
     1. Create a Project in [Google Cloud Console](https://console.cloud.google.com/).
     2. Create an OAuth 2.0 Client ID (Web Application).
     3. Add Authorized Redirect URI: `http://localhost:8080/auth`.
     4. Enter Client ID & Secret in Settings and click "Sign in with Google".
   - Enter your **Slack Webhook URL**.

## Architecture
- **Framework**: NiceGUI (FastAPI + Vue)
- **Database**: SQLite (Async)
- **News Source**: Google News RSS
- **AI**: Gemini 1.5 Flash / Pro (Configurable)
