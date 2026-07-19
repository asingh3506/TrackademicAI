"""
server.py
FastAPI server that wraps Canvas scraper data.
Credentials prompted at startup - never stored on disk.
Cache is in-memory only (refreshes on demand or after TTL).

Endpoints:
  GET /                    - health check + cache status
  GET /courses             - list active courses
  GET /assignments         - all assignments across all courses
  GET /assignments/upcoming - assignments due in next N days
  GET /announcements       - recent announcements
  GET /grades              - current grades per course
  GET /files               - course files
  GET /summary             - everything in one shot (AI-agent-friendly)
  POST /refresh            - force re-scrape
  POST /gemini             - Gemini API proxy (key never sent to browser)
"""

import asyncio
import getpass
import sys
import httpx
from io import BytesIO
from pypdf import PdfReader
from pptx import Presentation
from datetime import datetime, timezone, timedelta
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
import uvicorn
import html
import os

from scraper import scrape_all

app = FastAPI(
    title="Trackademic",
    description="Serves your Canvas data to AI agents.",
    version="1.0.0",
)

# Allow AI agents (and local dev) to call this API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve static assets (icons, css, etc.)
_static_dir = os.path.join(os.path.dirname(__file__), "static")
app.mount("/static", StaticFiles(directory=_static_dir), name="static")

# --- In-memory state ---
_cache: dict = {}
_cache_time: Optional[datetime] = None
_credentials: dict = {}
CACHE_TTL_MINUTES = 30  # auto-stale after 30 mins


def _is_cache_fresh() -> bool:
    if not _cache or not _cache_time:
        return False
    age = datetime.utcnow() - _cache_time
    return age < timedelta(minutes=CACHE_TTL_MINUTES)

def paginate(data: list, page: int, limit: int):
    """Helper to paginate large lists."""
    start = (page - 1) * limit
    return {
        "page": page,
        "limit": limit,
        "total_items": len(data),
        "total_pages": (len(data) + limit - 1) // limit,
        "data": data[start:start+limit]
    }


async def _ensure_data(force: bool = False):
    """Refresh cache if stale or forced."""
    global _cache, _cache_time
    if not force and _is_cache_fresh():
        return
    print("[*] Running scraper...")
    data = await scrape_all(_credentials["username"], _credentials["password"])
    if "error" in data:
        raise HTTPException(status_code=401, detail=data["error"])
    _cache = data
    _cache_time = datetime.utcnow()
    print(f"[*] Cache refreshed at {_cache_time.isoformat()}Z")


# --- Routes ---

@app.on_event("startup")
async def startup_event():
    print("\n[*] Server started. Scraping is disabled — serving landing page only.")
    print("[*] To re-enable scraping, run: python3 server.py --scrape\n")

@app.get("/")
async def homepage():
    """Serve the Trackademic landing page."""
    index_path = os.path.join(_static_dir, "index.html")
    return FileResponse(index_path, media_type="text/html")


@app.get("/robots.txt")
async def robots():
    """Serve robots.txt — allows all AI crawlers."""
    return FileResponse(os.path.join(_static_dir, "robots.txt"), media_type="text/plain")


@app.post("/gemini")
async def gemini_proxy(request: Request):
    """
    Proxy Gemini API requests so the key never touches the browser or git.
    Reads GEMINI_API_KEY from environment. Accepts the same JSON body
    that the Generative Language API expects, plus a top-level 'model' field.
    """
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise HTTPException(status_code=500, detail="GEMINI_API_KEY not set on server")

    body = await request.json()
    model = body.pop("model", "gemini-2.0-flash-lite")

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(url, json=body)

    return JSONResponse(status_code=resp.status_code, content=resp.json())


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "cache_fresh": _is_cache_fresh(),
        "last_scraped": _cache_time.isoformat() + "Z" if _cache_time else None,
        "courses_cached": len(_cache.get("courses", [])),
    }


@app.get("/courses")
async def courses():
    await _ensure_data()
    return {
        "count": len(_cache["courses"]),
        "courses": _cache["courses"],
    }


@app.get("/assignments")
async def assignments(course_name: Optional[str] = Query(None, description="Filter by course name (partial match)")):
    await _ensure_data()
    data = _cache["assignments"]
    if course_name:
        data = [a for a in data if course_name.lower() in a["course"].lower()]
    return {
        "count": len(data),
        "assignments": data,
    }


@app.get("/assignments/upcoming")
async def upcoming_assignments(days: int = Query(7, description="How many days ahead to look")):
    await _ensure_data()
    now = datetime.now(timezone.utc)
    cutoff = now + timedelta(days=days)
    upcoming = []
    for a in _cache["assignments"]:
        due = a.get("due_at", "No due date")
        if due == "No due date":
            continue
        try:
            # Parse the formatted due date back
            due_dt = datetime.strptime(due, "%a %b %d, %Y at %I:%M %p UTC")
            due_dt = due_dt.replace(tzinfo=timezone.utc)
            if now <= due_dt <= cutoff:
                upcoming.append(a)
        except Exception:
            continue
    return {
        "days_ahead": days,
        "count": len(upcoming),
        "assignments": upcoming,
    }


@app.get("/announcements")
async def announcements(course_name: Optional[str] = Query(None)):
    await _ensure_data()
    data = _cache["announcements"]
    if course_name:
        data = [a for a in data if course_name.lower() in a["course"].lower()]
    return {
        "count": len(data),
        "announcements": data,
    }


@app.get("/grades")
async def grades():
    await _ensure_data()
    return {
        "count": len(_cache["grades"]),
        "grades": _cache["grades"],
    }


@app.get("/files")
async def files(course_name: Optional[str] = Query(None), page: int = Query(1), limit: int = Query(20)):
    await _ensure_data()
    data = _cache["files"]
    if course_name:
        data = [f for f in data if course_name.lower() in f["course"].lower()]
    return paginate(data, page, limit)


@app.get("/files/{file_id}/text")
async def get_file_text(file_id: int):
    """Download a file via its cached URL and extract text (PDF/PPTX)."""
    await _ensure_data()
    file_info = next((f for f in _cache.get("files", []) if f.get("id") == file_id), None)
    if not file_info:
        raise HTTPException(status_code=404, detail="File not found in cache")
    
    url = file_info.get("url")
    if not url:
        raise HTTPException(status_code=400, detail="File has no download URL")
        
    try:
        # Download file
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(url, follow_redirects=True)
            resp.raise_for_status()
            content = resp.content
            
        ext = file_info.get("name", "").lower().split(".")[-1]
        text = ""
        
        if ext == "pdf":
            reader = PdfReader(BytesIO(content))
            for page in reader.pages:
                text += page.extract_text() + "\n"
        elif ext == "pptx":
            prs = Presentation(BytesIO(content))
            for slide in prs.slides:
                for shape in slide.shapes:
                    if hasattr(shape, "text"):
                        text += shape.text + "\n"
        else:
            # Fallback to plain text assumption
            text = content.decode("utf-8", errors="ignore")
            
        return {
            "id": file_id,
            "name": file_info.get("name"),
            "text": text[:50000] # Cap length to prevent blowing up the agent context
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to extract text: {e}")



@app.get("/transcripts")
async def get_transcripts(course_name: Optional[str] = Query(None), page: int = Query(1), limit: int = Query(20)):
    """Retrieve paginated transcripts"""
    await _ensure_data()
    data = _cache.get("transcripts", [])
    if course_name:
        data = [t for t in data if course_name.lower() in t["course"].lower()]
    return paginate(data, page, limit)


@app.get("/toc")
async def toc():
    """Table of contents for the agent to navigate."""
    await _ensure_data()
    return {
        "scraped_at": _cache.get("scraped_at", datetime.utcnow().isoformat()),
        "courses": _cache.get("courses", []),
        "counts": {
            "assignments": len(_cache.get("assignments", [])),
            "files": len(_cache.get("files", [])),
            "transcripts": len(_cache.get("transcripts", [])),
            "announcements": len(_cache.get("announcements", []))
        },
        "endpoints": [
            "/toc",
            "/assignments?page=1&limit=20",
            "/files?page=1&limit=20",
            "/transcripts?page=1&limit=20"
        ]
    }


@app.get("/summary")
async def summary():
    """
    Massive payload dump specifically designed for AI Knowledge Source web-scraping.
    Returns the entirety of the cache in one giant wall of JSON.
    """
    await _ensure_data()

    # Build upcoming (next 7 days) for the summary
    now = datetime.now(timezone.utc)
    cutoff = now + timedelta(days=7)
    upcoming = []
    for a in _cache["assignments"]:
        due = a.get("due_at", "No due date")
        if due == "No due date":
            continue
        try:
            due_dt = datetime.strptime(due, "%a %b %d, %Y at %I:%M %p UTC")
            due_dt = due_dt.replace(tzinfo=timezone.utc)
            if now <= due_dt <= cutoff:
                upcoming.append(a)
        except Exception:
            continue

    return {
        "scraped_at": _cache.get("scraped_at"),
        "courses": _cache.get("courses", []),
        "upcoming_assignments_7_days": upcoming,
        "all_assignments": _cache.get("assignments", []),
        "recent_announcements": _cache.get("announcements", [])[:20],
        "grades": _cache.get("grades", []),
        "files_count": len(_cache.get("files", [])),
        "files": _cache.get("files", []),
        "transcripts": _cache.get("transcripts", []),
    }


@app.get("/website", response_class=HTMLResponse)
async def website():
    """Outputs everything as a giant HTML document so native Web Crawlers can ingest it."""
    await _ensure_data()
    
    out = "<html><head><title>My Canvas Knowledge Base</title></head><body>\n"
    out += "<h1>Canvas Master Knowledge Base</h1>\n"
    
    # --- Assignments ---
    out += "<h2>Assignments (Unsubmitted)</h2>\n<ul>\n"
    for a in _cache.get("assignments", []):
        state = a.get("submission_state", "").lower()
        if state not in ("submitted", "graded"):
            out += f"<li><strong>{html.escape(a.get('name', ''))}</strong> ({html.escape(a.get('course', ''))}) - Due: {html.escape(str(a.get('due_at', '')))}<br>Description: {html.escape(a.get('description', ''))}</li>\n"
    out += "</ul>\n"
    
    # --- Lecture Transcripts ---
    out += "<h2>Lecture Transcripts</h2>\n"
    for t in _cache.get("transcripts", []):
        out += f"<h3>{html.escape(t.get('course', ''))} - {html.escape(t.get('title', ''))}</h3>\n"
        out += f"<p>{html.escape(t.get('transcript', t.get('text', '')))}</p>\n"

    # --- Course Slides & Documents ---
    out += "<h2>Course Slides and Documents</h2>\n"
    files_with_text = [f for f in _cache.get("files", []) if f.get("extracted_text")]
    if files_with_text:
        # Group by course
        courses_seen = {}
        for f in files_with_text:
            c = f.get("course", "Unknown")
            if c not in courses_seen:
                courses_seen[c] = []
            courses_seen[c].append(f)
        
        for course_name, course_files in courses_seen.items():
            out += f"<h3>{html.escape(course_name)}</h3>\n"
            for f in course_files:
                out += f"<h4>{html.escape(f.get('name', ''))} (Folder: {html.escape(f.get('folder', ''))})</h4>\n"
                out += f"<p>{html.escape(f.get('extracted_text', ''))}</p>\n"
    else:
        out += "<p>No slide text extracted yet.</p>\n"

    out += "</body></html>"
    return out


@app.post("/refresh")
async def refresh():
    """Force a fresh scrape, ignoring cache."""
    await _ensure_data(force=True)
    return {
        "status": "refreshed",
        "scraped_at": _cache.get("scraped_at"),
        "courses": len(_cache.get("courses", [])),
        "assignments": len(_cache.get("assignments", [])),
        "announcements": len(_cache.get("announcements", [])),
        "files": len(_cache.get("files", [])),
    }


# --- Startup ---

def prompt_credentials():
    """Prompt for Canvas credentials at startup - never written to disk."""
    print("\n Trackademic — Canvas Bridge")
    print("=" * 40)
    print("Credentials are held in memory only.")
    print("They are never written to disk or logged.\n")
    username = input("Canvas Username: ").strip()
    password = getpass.getpass("Password: ")
    return username, password


if __name__ == "__main__":
    import sys
    if "--scrape" in sys.argv:
        username, password = prompt_credentials()
        _credentials["username"] = username
        _credentials["password"] = password
        print("\n[*] Starting with scraping enabled.")
    else:
        print("\n[*] Starting in web-only mode (no scraping).")
        print("[*] To enable scraping, run: python3 server.py --scrape")

    print("[*] Trackademic is live at http://localhost:8000")
    print("[*] Press Ctrl+C to stop.\n")

    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="warning")
