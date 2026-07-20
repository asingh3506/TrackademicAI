# Canvas-TerpAI Bridge

Connects your UMD ELMS-Canvas account to a TerpAI agent via a local FastAPI server.
Playwright logs in via CAS SSO - no API token needed.

---

## Setup (one time)

```bash
# 1. Clone / download this folder, then:
cd canvas-terpai

# 2. Install Python deps
pip install -r requirements.txt

# 3. Install Playwright browser
playwright install chromium
```

---

## Run

```bash
python server.py
```

You'll be prompted for your UMD Directory ID and password.
Credentials stay in memory only - never written to disk.

Server starts at: http://localhost:8000

---

## Endpoints

| Endpoint | What it returns |
|---|---|
| `GET /` | Health check + cache status |
| `GET /courses` | All active courses |
| `GET /assignments` | All assignments (optional `?course_name=` filter) |
| `GET /assignments/upcoming` | Due in next N days (`?days=7`) |
| `GET /announcements` | Recent announcements |
| `GET /grades` | Current grades per course |
| `GET /files` | Course files |
| `GET /summary` | Everything in one call - use this for TerpAI |
| `POST /refresh` | Force a fresh scrape |

---

## Connect to TerpAI

### Step 1 - Expose locally with ngrok (optional, for TerpAI to reach you)

```bash
# Install ngrok: https://ngrok.com/download
ngrok http 8000
```

Copy the `https://xxxx.ngrok-free.app` URL it gives you.

### Step 2 - Create a Personal Agent in TerpAI

1. Go to terpai.umd.edu
2. Click **Explore Agents** - **Create Personal Agent**
3. Give it a name like "Canvas Assistant"

### Step 3 - Add a Connection

1. In your agent settings, go to **Connections**
2. Add a new connection - choose **HTTP / REST API**
3. Base URL: `http://localhost:8000` (or your ngrok URL)
4. No auth needed (it's local)

### Step 4 - Add instructions to your agent

Paste this as the agent system prompt:

```
You are a Canvas academic assistant for a UMD grad student.
You have access to their live ELMS-Canvas data via an API.

To answer questions, call GET /summary to get all data at once, or use
specific endpoints for targeted queries:
- /assignments/upcoming?days=7 for deadlines this week
- /grades for current grades
- /announcements for recent announcements
- /files for course materials

Always mention when data was last scraped (scraped_at field).
If asked to refresh data, call POST /refresh first.

Be concise and academic-context-aware. Prioritize upcoming deadlines.
```

---

## Cache

- Data is cached in memory for 30 minutes
- Hit `POST /refresh` or restart to force a fresh scrape
- First request after startup triggers the scrape (~20-30 seconds)

---

## Notes

- CAS SSO login uses a headless Chromium browser - it should work but
  UMD may occasionally require Duo 2FA. If login fails, try running
  with `headless=False` in scraper.py for debugging.
- Files endpoint is capped at 50 per course to keep responses fast.
- Announcements are capped at 10 most recent per course.
