# Trackademic

A reusable suite of AI agents for university students — powered by your school's Canvas LMS data.

Connects any Canvas-based LMS account to AI agents via a local FastAPI server.
Playwright logs in via your institution's SSO — no API token needed.

---

## Agents

| Agent | Function |
|---|---|
| **Insighter** | Campus intelligence dashboard — surfaces student pain points with data |
| **Navigatrix** | Real-time transit & parking guidance |
| **Nutrify** | Dining hall decoder — meals, nutrition, swipe planning |
| **kNight** | Late-night campus safety companion |
| **Studbud** | Academic AI — lectures, slides, study itineraries, Canvas assignments |

---

## Setup

```bash
# 1. Clone the repo
git clone https://github.com/your-org/trackademic.git
cd trackademic

# 2. Set your Canvas instance URL
export CANVAS_BASE_URL=https://yourschool.instructure.com

# 3. (Optional) Set your Gemini API key for the AI Lab
export GEMINI_API_KEY=your_key_here

# 4. Install Python deps
pip install -r requirements.txt

# 5. Install Playwright browser
playwright install chromium
```

---

## Run

```bash
# Landing page only (no scraping)
python server.py

# With Canvas scraping enabled
python server.py --scrape
```

You'll be prompted for your Canvas username and password.
Credentials stay in memory only — never written to disk.

Server starts at: http://localhost:8000

---

## Endpoints

| Endpoint | What it returns |
|---|---|
| `GET /` | Landing page |
| `GET /courses` | All active courses |
| `GET /assignments` | All assignments (optional `?course_name=` filter) |
| `GET /assignments/upcoming` | Due in next N days (`?days=7`) |
| `GET /announcements` | Recent announcements |
| `GET /grades` | Current grades per course |
| `GET /files` | Course files |
| `GET /summary` | Everything in one call |
| `POST /refresh` | Force a fresh scrape |

---

## Connect to an AI Agent

### Step 1 — Expose locally with ngrok (so the agent can reach you)

```bash
ngrok http 8000
```

Copy the `https://xxxx.ngrok-free.app` URL.

### Step 2 — Create an agent on your preferred AI platform

Add an HTTP connection pointing at `http://localhost:8000` (or your ngrok URL).

### Step 3 — Paste this system prompt

```
You are a Canvas academic assistant for a university student.
You have access to their live Canvas data via an API.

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

## Configuration

| Environment Variable | Default | Description |
|---|---|---|
| `CANVAS_BASE_URL` | `https://canvas.instructure.com` | Your institution's Canvas URL |
| `GEMINI_API_KEY` | *(none)* | Enables the AI Lab on the landing page |

---

## Notes

- SSO login uses a headless Chromium browser — works with most CAS/Shibboleth setups.
  If login fails, set `headless=False` in `scraper.py` for debugging.
- Files endpoint is capped at 50 per course to keep responses fast.
- Announcements are capped at 10 most recent per course.
- Data is cached in memory for 30 minutes. Hit `POST /refresh` to force a fresh scrape.
