"""
iCal / ICS adapter — academic calendar, course schedules, event feeds.
Works with any university that publishes .ics files (virtually all of them).
Data source for: Studbud, NiteGuide
"""
import httpx
from datetime import datetime, date, timedelta
from icalendar import Calendar, Event

HEADERS = {"User-Agent": "Trackademic/1.0"}


async def fetch_ical(url: str) -> Calendar:
    """Download and parse an ICS calendar file."""
    async with httpx.AsyncClient(headers=HEADERS, timeout=15.0, follow_redirects=True) as client:
        resp = await client.get(url)
        resp.raise_for_status()
    return Calendar.from_ical(resp.content)


def parse_events(cal: Calendar, days_ahead: int = 30) -> list:
    """Extract events from a Calendar object within the upcoming N days."""
    today = date.today()
    cutoff = today + timedelta(days=days_ahead)
    events = []

    for component in cal.walk():
        if not isinstance(component, Event):
            continue

        dtstart = component.get("dtstart")
        if not dtstart:
            continue

        start = dtstart.dt
        if isinstance(start, datetime):
            start = start.date()

        if not (today <= start <= cutoff):
            continue

        dtend = component.get("dtend")
        end = dtend.dt if dtend else None
        if isinstance(end, datetime):
            end = end.date()

        events.append({
            "summary": str(component.get("summary", "")),
            "start": start.isoformat(),
            "end": end.isoformat() if end else None,
            "location": str(component.get("location", "")),
            "description": str(component.get("description", ""))[:300],
            "uid": str(component.get("uid", "")),
        })

    events.sort(key=lambda e: e["start"])
    return events


async def fetch_academic_calendar(url: str, days_ahead: int = 60) -> dict:
    """Fetch and parse a university's academic calendar ICS."""
    cal = await fetch_ical(url)
    events = parse_events(cal, days_ahead)

    # Categorize by keyword
    categories: dict[str, list] = {
        "deadlines": [],
        "holidays": [],
        "exams": [],
        "registration": [],
        "other": [],
    }
    kw_map = {
        "deadlines": ["deadline", "last day", "withdrawal", "drop", "due"],
        "holidays": ["holiday", "break", "recess", "no class", "closed"],
        "exams": ["exam", "final", "midterm", "test", "quiz"],
        "registration": ["registration", "enroll", "advising", "add/drop"],
    }
    for event in events:
        summary_lower = event["summary"].lower()
        placed = False
        for cat, keywords in kw_map.items():
            if any(k in summary_lower for k in keywords):
                categories[cat].append(event)
                placed = True
                break
        if not placed:
            categories["other"].append(event)

    return {
        "total_events": len(events),
        "upcoming_events": events[:10],
        "by_category": categories,
        "fetched_at": datetime.utcnow().isoformat() + "Z",
    }


async def fetch_course_schedule(ics_url: str) -> list:
    """Parse a personal course schedule ICS (e.g., exported from Canvas/SIS)."""
    cal = await fetch_ical(ics_url)
    return parse_events(cal, days_ahead=120)
