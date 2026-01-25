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
   python src/main.py
   ```
   Access the dashboard at `http://localhost:8080`.

3. **Configure**
   - Go to "Settings" in the dashboard.
   - Enter your **Gemini API Key** and **Slack Webhook URL**.

## Architecture
- **Framework**: NiceGUI (FastAPI + Vue)
- **Database**: SQLite (Async)
- **News Source**: Google News RSS
- **AI**: Gemini 1.5 Flash
