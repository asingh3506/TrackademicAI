"""
Nutrislice adapter — dining menu and nutrition data.
Nutrislice is used by hundreds of US universities.
Public JSON API, no auth required.
Data source for: Nutrify
"""
import httpx
from datetime import date, datetime

HEADERS = {"User-Agent": "Trackademic/1.0"}


def _base_url(subdomain: str) -> str:
    return f"https://{subdomain}.nutrislice.com"


async def fetch_dining_locations(subdomain: str) -> list:
    """Get list of dining halls / locations."""
    url = f"{_base_url(subdomain)}/menu/api/dining-locations/"
    async with httpx.AsyncClient(headers=HEADERS, timeout=10.0, follow_redirects=True) as client:
        resp = await client.get(url)
        resp.raise_for_status()
    data = resp.json()
    locations = []
    for loc in data:
        locations.append({
            "id": loc.get("id"),
            "name": loc.get("name"),
            "slug": loc.get("slug"),
            "image": loc.get("location_image_url"),
            "hours": loc.get("schedule_menu_hours_list", []),
        })
    return locations


async def fetch_menu_today(subdomain: str, location_slug: str) -> dict:
    """Fetch today's menu for a specific dining location."""
    today = date.today().strftime("%Y/%m/%d")
    url = f"{_base_url(subdomain)}/menu/api/weeks/week/current/{location_slug}/{today}/"
    async with httpx.AsyncClient(headers=HEADERS, timeout=10.0, follow_redirects=True) as client:
        resp = await client.get(url)
        resp.raise_for_status()
    data = resp.json()

    today_str = date.today().isoformat()
    menu_items = []

    for day in data.get("days", []):
        if day.get("date", "").startswith(today_str):
            for menu in day.get("menus", []):
                meal_name = menu.get("name", "")
                for section in menu.get("menu_items", []):
                    food = section.get("food")
                    if not food:
                        continue
                    menu_items.append({
                        "meal": meal_name,
                        "name": food.get("name"),
                        "description": food.get("description", ""),
                        "calories": _get_nutrient(food, "calories"),
                        "protein_g": _get_nutrient(food, "protein"),
                        "carbs_g": _get_nutrient(food, "total_carbohydrate"),
                        "fat_g": _get_nutrient(food, "total_fat"),
                        "allergens": food.get("allergens", []),
                        "vegan": food.get("is_vegan", False),
                        "vegetarian": food.get("is_vegetarian", False),
                        "gluten_free": food.get("gluten_free", False),
                        "image": food.get("image_url"),
                    })
            break

    meals = {}
    for item in menu_items:
        meals.setdefault(item["meal"], []).append(item)

    return {
        "location": location_slug,
        "date": today_str,
        "meals": meals,
        "total_items": len(menu_items),
        "pulled_at": datetime.utcnow().isoformat() + "Z",
    }


async def fetch_all_menus_today(subdomain: str) -> list:
    """Fetch today's menu for every dining location."""
    locations = await fetch_dining_locations(subdomain)
    results = []
    import asyncio
    async def _fetch_one(loc):
        try:
            menu = await fetch_menu_today(subdomain, loc["slug"])
            return {**loc, "menu": menu}
        except Exception:
            return {**loc, "menu": None}
    results = await asyncio.gather(*[_fetch_one(loc) for loc in locations])
    return list(results)


def _get_nutrient(food: dict, key: str):
    for n in food.get("nutrients", []):
        if n.get("nutrient_name", "").lower().replace(" ", "_") == key:
            return n.get("value")
    return None
