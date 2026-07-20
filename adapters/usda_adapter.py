"""
USDA FoodData Central adapter — authoritative nutritional data for any food item.
Completely free REST API.
Data source for: Nutrify
"""
import httpx

BASE = "https://api.nal.usda.gov/fdc/v1"
DEMO_KEY = "DEMO_KEY"  # Works for low usage; users can set FDC_API_KEY env var


async def search_food(query: str, api_key: str = DEMO_KEY, page_size: int = 10) -> list:
    """Search USDA database for a food item and return nutrition info."""
    url = f"{BASE}/foods/search"
    params = {
        "query": query,
        "api_key": api_key,
        "pageSize": page_size,
        "dataType": "Survey (FNDDS),SR Legacy",
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()

    results = []
    for food in resp.json().get("foods", []):
        nutrients = {n["nutrientName"]: n["value"] for n in food.get("foodNutrients", [])}
        results.append({
            "fdc_id": food.get("fdcId"),
            "name": food.get("description"),
            "brand": food.get("brandOwner"),
            "calories": nutrients.get("Energy"),
            "protein_g": nutrients.get("Protein"),
            "carbs_g": nutrients.get("Carbohydrate, by difference"),
            "fat_g": nutrients.get("Total lipid (fat)"),
            "fiber_g": nutrients.get("Fiber, total dietary"),
            "sugar_g": nutrients.get("Sugars, total including NLEA"),
            "sodium_mg": nutrients.get("Sodium, Na"),
            "calcium_mg": nutrients.get("Calcium, Ca"),
            "iron_mg": nutrients.get("Iron, Fe"),
        })
    return results


async def enrich_menu_items(items: list, api_key: str = DEMO_KEY) -> list:
    """Add USDA nutrition data to menu items that are missing it."""
    import asyncio
    enriched = []
    async def _enrich_one(item):
        if item.get("calories") is not None:
            return item
        results = await search_food(item["name"], api_key, page_size=1)
        if results:
            usda = results[0]
            return {**item,
                    "calories": item.get("calories") or usda.get("calories"),
                    "protein_g": item.get("protein_g") or usda.get("protein_g"),
                    "carbs_g": item.get("carbs_g") or usda.get("carbs_g"),
                    "fat_g": item.get("fat_g") or usda.get("fat_g"),
                    "usda_enriched": True}
        return item
    enriched = await asyncio.gather(*[_enrich_one(i) for i in items[:20]])
    return list(enriched)
