"""
Parking adapter — scrapes university parking permit, availability, and citation data.
Falls back to generic CSS/table parsing since most universities use different systems.
Universities using SpotHero, ParkWhiz, or T2 Systems get dedicated parsers.
Data source for: Navigatrix
"""
import httpx
import re
from bs4 import BeautifulSoup
from datetime import datetime

HEADERS = {"User-Agent": "Trackademic/1.0 (open-source university app)"}


async def fetch_parking_page(url: str) -> str:
    """Fetch raw HTML of a university parking page."""
    async with httpx.AsyncClient(headers=HEADERS, timeout=15.0, follow_redirects=True) as client:
        resp = await client.get(url)
        resp.raise_for_status()
    return resp.text


def parse_parking_lots(html: str) -> list:
    """
    Generic parking lot parser.
    Extracts lot names, availability text, and any percentage/count mentions.
    """
    soup = BeautifulSoup(html, "lxml")
    lots = []

    tables = soup.find_all("table")
    for table in tables:
        rows = table.find_all("tr")
        if len(rows) < 2:
            continue
        header_cells = [th.get_text(strip=True).lower() for th in rows[0].find_all(["th", "td"])]
        if not any(k in " ".join(header_cells) for k in ["lot", "garage", "parking", "structure"]):
            continue
        for row in rows[1:]:
            cells = [td.get_text(strip=True) for td in row.find_all("td")]
            if not cells:
                continue
            record = dict(zip(header_cells, cells))
            lots.append({
                "name": record.get("lot") or record.get("garage") or record.get("name") or cells[0],
                "availability": record.get("availability") or record.get("spaces") or record.get("open spaces"),
                "status": record.get("status") or record.get("permit type"),
                "notes": record.get("notes") or record.get("comments"),
            })
        if lots:
            break

    if not lots:
        for item in soup.find_all(["div", "li", "p"], class_=re.compile(r"lot|parking|garage", re.I)):
            text = item.get_text(strip=True)
            if len(text) > 3:
                numbers = re.findall(r"\d+", text)
                lots.append({
                    "name": text[:80],
                    "availability": numbers[0] if numbers else None,
                    "status": None,
                    "notes": None,
                })

    return lots


async def fetch_t2_availability(api_url: str) -> list:
    """T2 Systems real-time parking API (used by many universities)."""
    async with httpx.AsyncClient(headers=HEADERS, timeout=10.0) as client:
        resp = await client.get(api_url)
        resp.raise_for_status()
    data = resp.json()
    lots = []
    for lot in data if isinstance(data, list) else data.get("lots", data.get("facilities", [])):
        lots.append({
            "id": lot.get("id") or lot.get("lotId"),
            "name": lot.get("name") or lot.get("lotName"),
            "total_spaces": lot.get("totalSpaces") or lot.get("capacity"),
            "available_spaces": lot.get("availableSpaces") or lot.get("available"),
            "occupancy_pct": _calc_pct(
                lot.get("availableSpaces"), lot.get("totalSpaces")
            ),
            "status": lot.get("status"),
            "lat": lot.get("latitude") or lot.get("lat"),
            "lng": lot.get("longitude") or lot.get("lng"),
        })
    return lots


async def fetch_parking_info(url: str, is_json: bool = False) -> dict:
    """Unified entry point: JSON API or HTML scrape."""
    if is_json:
        lots = await fetch_t2_availability(url)
    else:
        html = await fetch_parking_page(url)
        lots = parse_parking_lots(html)

    available = [l for l in lots if _is_available(l)]
    return {
        "total_lots": len(lots),
        "lots_with_availability": len(available),
        "lots": lots,
        "fetched_at": datetime.utcnow().isoformat() + "Z",
    }


def _calc_pct(available, total):
    try:
        return round((1 - int(available) / int(total)) * 100, 1)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _is_available(lot: dict) -> bool:
    avail = lot.get("available_spaces") or lot.get("availability") or ""
    status = (lot.get("status") or "").lower()
    if "full" in status or "closed" in status:
        return False
    if str(avail).isdigit() and int(avail) > 0:
        return True
    return False
