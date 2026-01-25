# NewsSentinel Specification

## 1. Project Overview
*   **Name**: NewsSentinel
*   **Objective**: An automated market intelligence system that monitors news based on specific investment hypotheses or market positions.
*   **Core Value**: Automated semantic filtering. Unlike simple keyword alerts, it uses LLMs to ask "Does this news actually impact my specific hypothesis?" to drastically reduce noise.
*   **Target Device**: Raspberry Pi 5 (Optimized for low resource usage).

## 2. User Stories
### Core Workflow
1.  **Manage Monitors**:
    *   User creates a "Monitor" (e.g., "EU Tech Regulation").
    *   Defines **Search Keywords** (for Google News) and a **Hypothesis** (for AI filtering).
    *   Toggles monitoring ON/OFF.
2.  **Test & Preview (Interactive Loop)**:
    *   **"Test Run"**: User can instantly fetch news and see the AI's reasoning *in the dashboard* before saving. This allows rapid iteration on the Hypothesis prompt.
3.  **Receive Notifications**:
    *   Slack notifications containing: Title, Source, Relevance Score (8/10), and a one-sentence "Why this matters".

### System Actions
*   **News Detection**: Periodic checks (e.g., every 1-4 hours).
*   **Semantic Filtering (AI)**:
    *   Gemini API evaluates relevance (0-10) based on the specific Hypothesis.
    *   Filters out low-scoring items (Noise).

## 3. Tech Stack (Optimized for Pi 5 & UX)

*   **Language**: **Python 3.10+**
    *   *Decision*: Chosen over Go/TypeScript because of the rich AI ecosystem (Gemini SDK) and the `NiceGUI` framework which allows rapid "Single-Dev" product iteration.
*   **Frontend & Application Server**: **NiceGUI**
    *   *Why*: Built on **FastAPI** & **Vue.js**.
    *   **Lightweight**: Uses significantly less RAM/CPU than Streamlit.
    *   **Async Native**: Handles background scheduling and UI updates in a single efficient process (Event Loop).
    *   **UX**: Provides a responsive, "app-like" feel without page reloads.
*   **Database**: **SQLite** (via **SQLModel**)
    *   *Why*: SQLModel provides Type Safety and Async support (Modern Python standard).
    *   *Storage*: Configurable path (e.g., external USB/SSD) to reduce SD card wear.
*   **News Source**: **Google News RSS**
    *   *Lib*: `feedparser`
    *   *Why*: Reliable, free, no rate-limiting issues like scraping, supports boolean queries (e.g., `"TSMC AND (Arizona OR Factory)"`).
*   **Scheduler**: **APScheduler** (AsyncIOScheduler)
    *   Running directly within the NiceGUI/FastAPI event loop.
*   **AI**: **Gemini 1.5 Flash** (via `google-generativeai`)
    *   Fast, cost-effective, large context window.

## 4. Data Models (SQLModel)

### `Monitor`
| Field | Type | Description |
|---|---|---|
| `id` | `int` | PK |
| `name` | `str` | Display Name |
| `rss_query` | `str` | Query for Google News RSS (e.g. `TSMC Arizona`) |
| `hypothesis` | `str` | Context for AI evaluation |
| `is_active` | `bool` | Default `True` |
| `last_run_at` | `datetime` | |
| `last_run_status`| `str` | e.g., "Found 2 relevant articles" |

### `NotificationLog`
| Field | Type | Description |
|---|---|---|
| `id` | `int` | PK |
| `monitor_id` | `int` | FK |
| `article_url` | `str` | Dedup key (Indexed) |
| `title` | `str` | |
| `relevance_score`| `int` | 0-10 |
| `reasoning` | `str` | AI explanation |
| `published_at` | `datetime` | Article date |
| `created_at` | `datetime` | Notification sent time |

### `Setting` (Key-Value Store)
*   Used for: `gemini_api_key`, `slack_webhook_url`, `check_interval_minutes`.

## 5. Architecture

```mermaid
graph TD
    User["User (Browser)"] <-->|Websocket/HTTP| NG["NiceGUI App (FastAPI)"]
    
    subgraph "Raspberry Pi 5"
        NG -- Reads/Writes --> DB[("SQLite DB")]
        
        subgraph "Async Loop"
            Scheduler[APScheduler] -- Triggers --> Worker[News Worker]
        end
        
        Worker -- 1. Fetch RSS --> GNews[Google News RSS]
        Worker -- 2. Check Dedup --> DB
        Worker -- 3. Analyze Content --> Gemini[Gemini API]
        Worker -- 4. Store Log --> DB
        Worker -- 5. Notify --> Slack[Slack Webhook]
        
        Worker -- Update UI State --> NG
    end
```

## 6. Prompt Design

**System Instruction**:
```text
You are a specialized market intelligence analyst.
Your job is to filter news based on a specific user hypothesis.

User Hypothesis: "{hypothesis}"

Input Article:
Title: "{title}"
Snippet: "{snippet}"

Analyze the article.
1. Assign a Relevance Score (0-10).
   - 10: Critical update directly impacting the hypothesis.
   - 0: Irrelevant.
2. Provide a 1-sentence reasoning.

Return JSON:
{
  "score": int,
  "reasoning": str,
  "notify": bool  // True if score >= 7
}
```

## 7. UX Design (NiceGUI)

### Layout
*   **Left Drawer**: Navigation (Dashboard, Settings, Logs).
*   **Main Content**: Cards and Tables.
*   **Theme**: Dark Mode (Professional Terminal vibe).

### Views
1.  **Dashboard**:
    *   Grid of **Monitor Cards**.
    *   Card shows: Name, Status (Active/Paused), Last Run stats.
    *   **Quick Toggle**: Switch Active/Paused directly on card.
2.  **Monitor Editor (The "Lab")**:
    *   **Input**: Query & Hypothesis.
    *   **Action**: "Test Fetch" button.
    *   **Result**: Displays top 3 articles from Google News + Live Gemini Analysis side-by-side.
    *   *Goal*: Users tweak the prompt until the AI "gets it".
3.  **Global Settings**:
    *   API Keys management.
    *   "Run frequency" slider (e.g., 15 mins to 24 hours).
