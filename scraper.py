"""
canvas_scraper.py
Logs into ELMS-Canvas via UMD CAS SSO using Playwright,
then scrapes courses, assignments, announcements, grades, and files.
Credentials are never stored - prompted at startup only.
"""

import asyncio
import json as _json
import os
import re
from io import BytesIO
from datetime import datetime
from playwright.async_api import async_playwright, TimeoutError as PWTimeout

import httpx
from pypdf import PdfReader
from pptx import Presentation

BASE_URL = "https://umd.instructure.com"

# Persistent disk cache so extracted slide text survives server restarts
_EXTRACTED_CACHE_PATH = os.path.join(os.path.dirname(__file__), "extracted_files.json")

def _load_extracted_cache() -> dict:
    if os.path.exists(_EXTRACTED_CACHE_PATH):
        try:
            with open(_EXTRACTED_CACHE_PATH, "r") as f:
                return _json.load(f)
        except Exception:
            pass
    return {}

def _save_extracted_cache(cache: dict):
    with open(_EXTRACTED_CACHE_PATH, "w") as f:
        _json.dump(cache, f)


async def login(page, username: str, password: str) -> bool:
    """Authenticate via UMD CAS SSO."""
    try:
        await page.goto(BASE_URL, wait_until="networkidle", timeout=30000)

        # CAS login form
        await page.fill("#username", username)
        await page.fill("#password", password)
        # Press Enter to submit the form instead of relying on a specific submit button selector
        await page.press("#password", "Enter")

        # Wait for Canvas dashboard (increased timeout for Duo 2FA)
        await page.wait_for_url(f"{BASE_URL}/**", timeout=60000)
        await page.wait_for_load_state("networkidle", timeout=60000)

        # Check we actually landed on Canvas
        if "umd.instructure.com" in page.url:
            return True
        return False

    except PWTimeout:
        return False


async def get_courses(page) -> list[dict]:
    """Get all active enrolled courses."""
    await page.goto(f"{BASE_URL}/api/v1/courses?enrollment_state=active&per_page=50",
                    wait_until="networkidle")
    import json
    content = await page.inner_text("body")
    try:
        courses = json.loads(content)
        return [
            {
                "id": c.get("id"),
                "name": c.get("name"),
                "course_code": c.get("course_code"),
                "term": c.get("enrollment_term_id"),
            }
            for c in courses if isinstance(c, dict) and "name" in c 
            and (c.get("name", "").startswith("ENPM") or c.get("course_code", "").startswith("ENPM"))
        ]
    except Exception:
        return []


async def get_assignments(page, course_id: int, course_name: str) -> list[dict]:
    """Get assignments + due dates for a course."""
    await page.goto(
        f"{BASE_URL}/api/v1/courses/{course_id}/assignments?per_page=50&order_by=due_at&include[]=submission",
        wait_until="networkidle"
    )
    import json
    content = await page.inner_text("body")
    try:
        assignments = json.loads(content)
        result = []
        for a in assignments:
            if not isinstance(a, dict):
                continue
            due = a.get("due_at")
            # Parse and format due date if present
            if due:
                try:
                    due_dt = datetime.fromisoformat(due.replace("Z", "+00:00"))
                    due_fmt = due_dt.strftime("%a %b %d, %Y at %I:%M %p UTC")
                except Exception:
                    due_fmt = due
            else:
                due_fmt = "No due date"

            result.append({
                "course": course_name,
                "course_id": course_id,
                "id": a.get("id"),
                "name": a.get("name"),
                "due_at": due_fmt,
                "points_possible": a.get("points_possible"),
                "submission_types": a.get("submission_types", []),
                "description": _strip_html(a.get("description") or ""),
                "html_url": a.get("html_url"),
                "submission_state": a.get("submission", {}).get("workflow_state", "unsubmitted"),
            })
        return result
    except Exception:
        return []


async def get_announcements(page, course_id: int, course_name: str) -> list[dict]:
    """Get recent announcements for a course."""
    await page.goto(
        f"{BASE_URL}/api/v1/courses/{course_id}/discussion_topics"
        f"?only_announcements=true&per_page=10&order_by=posted_at",
        wait_until="networkidle"
    )
    import json
    content = await page.inner_text("body")
    try:
        announcements = json.loads(content)
        result = []
        for a in announcements:
            if not isinstance(a, dict):
                continue
            result.append({
                "course": course_name,
                "course_id": course_id,
                "title": a.get("title"),
                "posted_at": a.get("posted_at"),
                "author": a.get("author", {}).get("display_name"),
                "message": _strip_html(a.get("message") or "")[:1000],  # cap length
                "html_url": a.get("html_url"),
            })
        return result
    except Exception:
        return []


async def get_grades(page, course_id: int, course_name: str) -> dict:
    """Get current grade/enrollment info for a course."""
    await page.goto(
        f"{BASE_URL}/api/v1/courses/{course_id}?include[]=total_scores&include[]=current_grading_period_scores",
        wait_until="networkidle"
    )
    import json
    content = await page.inner_text("body")
    try:
        data = json.loads(content)
        enrollment = next(
            (e for e in data.get("enrollments", []) if e.get("type") == "student"),
            {}
        )
        return {
            "course": course_name,
            "course_id": course_id,
            "current_score": enrollment.get("computed_current_score"),
            "final_score": enrollment.get("computed_final_score"),
            "current_grade": enrollment.get("computed_current_grade"),
            "final_grade": enrollment.get("computed_final_grade"),
        }
    except Exception:
        return {"course": course_name, "course_id": course_id, "error": "Could not fetch grades"}


async def _get_all_folders(page, course_id: int) -> list[dict]:
    """Recursively fetch all folders in a course."""
    folders = []
    page_num = 1
    while True:
        await page.goto(
            f"{BASE_URL}/api/v1/courses/{course_id}/folders?per_page=100&page={page_num}",
            wait_until="networkidle"
        )
        content = await page.inner_text("body")
        try:
            batch = _json.loads(content)
            if not isinstance(batch, list) or len(batch) == 0:
                break
            folders.extend(batch)
            if len(batch) < 100:
                break
            page_num += 1
        except Exception:
            break
    return folders


async def get_files(page, course_id: int, course_name: str, context=None) -> list[dict]:
    """Recursively get ALL files across all subfolders, then extract text from PDFs/PPTXs."""
    # Step 1: Get every folder in the course
    folders = await _get_all_folders(page, course_id)
    print(f"    -> Found {len(folders)} folders in {course_name}")

    # Step 2: Get files from each folder
    all_raw_files = []
    for folder in folders:
        fid = folder.get("id")
        if not fid:
            continue
        folder_name = folder.get("full_name", "")
        pg = 1
        while True:
            await page.goto(
                f"{BASE_URL}/api/v1/folders/{fid}/files?per_page=100&page={pg}",
                wait_until="networkidle"
            )
            content = await page.inner_text("body")
            try:
                batch = _json.loads(content)
                if not isinstance(batch, list) or len(batch) == 0:
                    break
                for f in batch:
                    if isinstance(f, dict):
                        f["_folder_path"] = folder_name
                        all_raw_files.append(f)
                if len(batch) < 100:
                    break
                pg += 1
            except Exception:
                break

    print(f"    -> Found {len(all_raw_files)} total files across all folders")

    # Step 3: Load disk cache for previously extracted text
    extracted_cache = _load_extracted_cache()

    # Step 4: Extract cookies from Playwright for authenticated downloads
    cookies_list = await context.cookies() if context else []
    cookie_header = "; ".join(f"{c['name']}={c['value']}" for c in cookies_list)

    # Step 5: Build result and extract text from slides
    result = []
    for f in all_raw_files:
        file_id = str(f.get("id", ""))
        name = f.get("display_name", "")
        ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
        url = f.get("url", "")

        entry = {
            "course": course_name,
            "course_id": course_id,
            "id": f.get("id"),
            "name": name,
            "folder": f.get("_folder_path", ""),
            "size_bytes": f.get("size"),
            "content_type": f.get("content-type"),
            "updated_at": f.get("updated_at"),
            "url": url,
            "extracted_text": None,
        }

        # Only extract text from slides/docs, skip huge files (>25MB)
        if ext in ("pdf", "pptx") and f.get("size", 0) < 25_000_000 and url:
            # Check disk cache first
            if file_id in extracted_cache:
                entry["extracted_text"] = extracted_cache[file_id]
                print(f"    -> [CACHED] {name}")
            else:
                # Download with authenticated cookies
                try:
                    headers = {"Cookie": cookie_header} if cookie_header else {}
                    async with httpx.AsyncClient(timeout=60.0) as client:
                        resp = await client.get(url, follow_redirects=True, headers=headers)
                        resp.raise_for_status()
                        raw = resp.content

                    # Sanity check: make sure we got a real file, not an HTML redirect
                    if raw[:5] in (b'<!doc', b'<!DOC', b'<html', b'<HTML'):
                        print(f"    -> [SKIP] {name} (got HTML redirect instead of file)")
                        result.append(entry)
                        continue

                    text = ""
                    if ext == "pdf":
                        reader = PdfReader(BytesIO(raw))
                        for p in reader.pages:
                            text += (p.extract_text() or "") + "\n"
                    elif ext == "pptx":
                        prs = Presentation(BytesIO(raw))
                        for slide in prs.slides:
                            for shape in slide.shapes:
                                if hasattr(shape, "text"):
                                    text += shape.text + "\n"

                    text = text.strip()[:30000]  # cap per file
                    if text:
                        entry["extracted_text"] = text
                        extracted_cache[file_id] = text
                        print(f"    -> [EXTRACTED] {name} ({len(text)} chars)")
                    else:
                        print(f"    -> [EMPTY] {name}")
                except Exception as e:
                    print(f"    -> [FAILED] {name}: {e}")

        result.append(entry)

    # Step 6: Save disk cache
    _save_extracted_cache(extracted_cache)

    return result


async def get_panopto_transcripts(context, course_id: int, course_name: str) -> list[dict]:
    """Navigate to Panopto LTI and extract transcripts from the last few videos."""
    page = await context.new_page()
    result = []
    try:
        await page.goto(f"{BASE_URL}/courses/{course_id}", wait_until="load")
        
        panopto_link = page.locator("a:has-text('Panopto Recordings')").first
        if not await panopto_link.is_visible():
            await page.close()
            return []
            
        # Robust navigation: Get the href and go there directly
        panopto_href = await panopto_link.get_attribute("href")
        if panopto_href:
            target_url = f"{BASE_URL}{panopto_href}" if panopto_href.startswith("/") else panopto_href
            await page.goto(target_url, wait_until="load")
        else:
            await panopto_link.click()
            await page.wait_for_load_state("load")
        
        # Wait for the LTI iframe (Canvas uses tool_content or tool_launch)
        iframe_element = await page.wait_for_selector("iframe.tool_launch, iframe#tool_content, iframe[id*='tool_content']", timeout=20000)
        frame = await iframe_element.content_frame()
        
        # Wait for Panopto interface to initialize
        await page.wait_for_timeout(3000)
        
        # If it's Network Security, look for 0101 folder
        if "Network Security" in course_name:
            try:
                folder = frame.locator("text='Sec 0101'").first
                await folder.wait_for(timeout=5000)
                await folder.click()
                await page.wait_for_timeout(5000)
                print("  -> Navigated to Sec 0101 folder")
            except Exception:
                pass # Folder maybe not found, just try to get videos
        
        # Wait for Panopto knock-out JS to render content
        await page.wait_for_timeout(5000)
        
        # Look at the videos, bypassing hidden JS templates
        videos = await frame.locator(".detail-title").all()
        valid_videos = []
        for video in videos:
            if await video.is_visible():
                href = await video.get_attribute("href")
                if href and "{{" not in href:
                    valid_videos.append(video)
                    
        for video in valid_videos[:3]:
            title = await video.inner_text()
            url = await video.get_attribute("href")
            
            import urllib.parse
            parsed = urllib.parse.urlparse(url)
            qs = urllib.parse.parse_qs(parsed.query)
            video_id = qs.get("id", [None])[0]
            
            if video_id:
                # Load the player in a new page to get transcripts
                vp = await context.new_page()
                try:
                    await vp.goto(url, wait_until="networkidle")
                    # Wait for Captions/Transcript tab and click it
                    try:
                        captions_tab = vp.locator("text='Captions'").first
                        await captions_tab.wait_for(timeout=10000)
                        await captions_tab.click()
                    except Exception:
                        print(f"  -> Could not find Captions tab for {title}")
                        
                    # Extract the text
                    await vp.wait_for_selector(".event-text, .caption-text, [class*='caption']", timeout=10000)
                    lines = await vp.locator(".event-text, .caption-text, [class*='caption']").all_inner_texts()
                    transcript_text = "\n".join(lines)
                    
                    if transcript_text.strip():
                        result.append({
                            "course": course_name,
                            "title": title,
                            "url": url,
                            "transcript": transcript_text[:15000] # Cap length
                        })
                except Exception as e:
                    print(f"  -> Transcript extraction failed for {title}: {e}")
                finally:
                    await vp.close()
                
    except Exception as e:
        print(f"  -> Panopto navigation failed for {course_name}: {repr(e)}")
        
    await page.close()
    return result


def _strip_html(html: str) -> str:
    """Remove HTML tags from a string."""
    clean = re.sub(r"<[^>]+>", " ", html)
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean


async def scrape_all(username: str, password: str) -> dict:
    """
    Full scrape - login then collect all data across all courses.
    Returns a dict ready to be served via FastAPI.
    """
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context()
        page = await context.new_page()

        print("[*] Logging into ELMS via CAS SSO...")
        success = await login(page, username, password)
        if not success:
            await browser.close()
            return {"error": "Login failed - check credentials or CAS is blocking headless login"}

        print("[*] Login successful. Fetching courses...")
        courses = await get_courses(page)
        print(f"[*] Found {len(courses)} active courses.")

        all_assignments = []
        all_announcements = []
        all_grades = []
        all_files = []
        all_transcripts = []

        for course in courses:
            cid = course["id"]
            cname = course["name"]
            print(f"  -> Scraping: {cname}")

            assignments = await get_assignments(page, cid, cname)
            all_assignments.extend(assignments)

            announcements = await get_announcements(page, cid, cname)
            all_announcements.extend(announcements)

            grade = await get_grades(page, cid, cname)
            all_grades.append(grade)

            files = await get_files(page, cid, cname, context=context)
            all_files.extend(files)
            
            # Scrape Panopto Transcripts — skip Network Security (no captions)
            if "693" not in cname and "Network Security" not in cname:
                transcripts = await get_panopto_transcripts(context, cid, cname)
                all_transcripts.extend(transcripts)
            else:
                print(f"    -> Skipping Panopto for {cname} (no captions available)")

        await browser.close()

        # Sort assignments by due date - undated go last
        def sort_key(a):
            due = a.get("due_at", "")
            return due if due != "No due date" else "zzz"

        all_assignments.sort(key=sort_key)

        print("[*] Scrape complete.")
        return {
            "scraped_at": datetime.utcnow().isoformat() + "Z",
            "courses": courses,
            "assignments": all_assignments,
            "announcements": all_announcements,
            "grades": all_grades,
            "files": all_files,
            "transcripts": all_transcripts,
        }
