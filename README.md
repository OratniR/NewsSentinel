# NewsSentinel

Automated market intelligence system for Raspberry Pi.

## Features
- **Smart Monitoring**: Filters news using Gemini AI based on your specific hypothesis.
- **Privacy First**: Runs locally on your device.
- **Dashboard**: Simple web UI to manage monitors and view status.
- **Notifications**: Slack integration for high-relevance alerts.

## Setup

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
