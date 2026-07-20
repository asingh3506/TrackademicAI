"""
Clery Act adapter — daily crime logs from university public safety pages.
US federal law requires every university to publish these.
Data source for: NiteGuide
"""
import httpx
import re
from datetime import datetime, date, timedelta
from bs4 import BeautifulSoup

HEADERS = {"User-Agent": "Trackademic/1.0 (open-source university app)"}


async def fetch_clery_log_html(url: str) -> list:
    """
    Parse a university's public daily crime log HTML page.
    Tries to find the data table regardless of exact column names.
    """
    async with httpx.AsyncClient(headers=HEADERS, timeout=15.0, follow_redirects=True) as client:
        resp = await client.get(url)
        resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "lxml")
    incidents = []

    tables = soup.find_all("table")
    for table in tables:
        headers_row = table.find("tr")
        if not headers_row:
            continue
        cols = [th.get_text(strip=True).lower() for th in headers_row.find_all(["th", "td"])]
        if not any(k in " ".join(cols) for k in ["incident", "offense", "crime", "nature"]):
            continue

        for row in table.find_all("tr")[1:]:
            cells = [td.get_text(strip=True) for td in row.find_all("td")]
            if len(cells) < 2:
                continue
            record = dict(zip(cols, cells))
            incidents.append({
                "date_reported": record.get("date reported") or record.get("date") or record.get("reported"),
                "incident_type": record.get("nature") or record.get("offense") or record.get("incident type") or record.get("crime"),
                "location": record.get("location") or record.get("general location"),
                "disposition": record.get("disposition") or record.get("case status"),
                "report_number": record.get("report #") or record.get("report number") or record.get("case #"),
            })
        if incidents:
            break

    return incidents


async def fetch_clery_log_json(url: str) -> list:
    """For universities that expose a JSON endpoint for crime log data."""
    async with httpx.AsyncClient(headers=HEADERS, timeout=15.0, follow_redirects=True) as client:
        resp = await client.get(url)
        resp.raise_for_status()
    data = resp.json()
    if isinstance(data, list):
        return data
    for key in ("incidents", "crimes", "records", "data", "results"):
        if key in data and isinstance(data[key], list):
            return data[key]
    return []


def analyze_incidents(incidents: list) -> dict:
    """Summarize incident list: counts by type, recent 7-day window, hotspots."""
    type_counts: dict[str, int] = {}
    location_counts: dict[str, int] = {}
    recent: list = []

    cutoff = date.today() - timedelta(days=7)

    for inc in incidents:
        itype = (inc.get("incident_type") or "Unknown").strip()
        loc = (inc.get("location") or "Unknown").strip()

        type_counts[itype] = type_counts.get(itype, 0) + 1
        location_counts[loc] = location_counts.get(loc, 0) + 1

        date_str = inc.get("date_reported", "")
        for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m-%d-%Y", "%B %d, %Y"):
            try:
                inc_date = datetime.strptime(date_str, fmt).date()
                if inc_date >= cutoff:
                    recent.append(inc)
                break
            except (ValueError, TypeError):
                pass

    top_types = sorted(type_counts.items(), key=lambda x: -x[1])[:10]
    top_locations = sorted(location_counts.items(), key=lambda x: -x[1])[:10]

    return {
        "total_incidents": len(incidents),
        "recent_7_days": len(recent),
        "recent_incidents": recent[:20],
        "top_incident_types": dict(top_types),
        "hotspot_locations": dict(top_locations),
        "analyzed_at": datetime.utcnow().isoformat() + "Z",
    }
