"""
Rate My Professor adapter — unofficial GraphQL API.
Works for all US/Canadian universities.
No auth required; endpoint is public.
Data source for: Studbud
"""
import httpx
import base64

GRAPHQL_URL = "https://www.ratemyprofessors.com/graphql"
HEADERS = {
    "User-Agent": "Trackademic/1.0",
    "Authorization": "Basic dGVzdDp0ZXN0",
    "Content-Type": "application/json",
    "Referer": "https://www.ratemyprofessors.com/",
}

SCHOOL_SEARCH_QUERY = """
query SchoolSearchQuery($query: String!) {
  newSearch {
    schools(query: $query) {
      edges {
        node {
          id
          name
          city
          state
          numRatings
          avgRating
        }
      }
    }
  }
}
"""

PROFESSOR_SEARCH_QUERY = """
query TeacherSearchQuery($schoolID: ID!, $query: String!) {
  newSearch {
    teachers(query: $query, schoolID: $schoolID, first: 10) {
      edges {
        node {
          id
          firstName
          lastName
          department
          avgRating
          numRatings
          avgDifficultyRounded
          wouldTakeAgainPercent
          teacherRatingTags {
            tagName
            tagCount
          }
          ratings(first: 5) {
            edges {
              node {
                comment
                qualityRating
                difficultyRatingRounded
                date
                class
                thumbsUpTotal
              }
            }
          }
        }
      }
    }
  }
}
"""


async def _gql(query: str, variables: dict) -> dict:
    async with httpx.AsyncClient(headers=HEADERS, timeout=15.0) as client:
        resp = await client.post(
            GRAPHQL_URL,
            json={"query": query, "variables": variables},
        )
        resp.raise_for_status()
    return resp.json()


async def search_school(name: str) -> list:
    """Find a university by name and return school objects with RMP IDs."""
    data = await _gql(SCHOOL_SEARCH_QUERY, {"query": name})
    edges = data.get("data", {}).get("newSearch", {}).get("schools", {}).get("edges", [])
    return [
        {
            "id": e["node"]["id"],
            "name": e["node"]["name"],
            "city": e["node"]["city"],
            "state": e["node"]["state"],
            "num_ratings": e["node"]["numRatings"],
            "avg_rating": e["node"]["avgRating"],
        }
        for e in edges
    ]


async def search_professor(school_id: str, professor_name: str) -> list:
    """Search for a professor at a specific school."""
    data = await _gql(PROFESSOR_SEARCH_QUERY, {"schoolID": school_id, "query": professor_name})
    edges = data.get("data", {}).get("newSearch", {}).get("teachers", {}).get("edges", [])
    professors = []
    for e in edges:
        node = e["node"]
        top_tags = sorted(
            node.get("teacherRatingTags", []),
            key=lambda t: -t.get("tagCount", 0)
        )[:5]
        recent_reviews = [
            {
                "comment": r["node"].get("comment", "")[:300],
                "quality": r["node"].get("qualityRating"),
                "difficulty": r["node"].get("difficultyRatingRounded"),
                "date": r["node"].get("date"),
                "course": r["node"].get("class"),
                "thumbs_up": r["node"].get("thumbsUpTotal"),
            }
            for r in node.get("ratings", {}).get("edges", [])
        ]
        professors.append({
            "id": node.get("id"),
            "name": f"{node.get('firstName')} {node.get('lastName')}",
            "department": node.get("department"),
            "avg_rating": node.get("avgRating"),
            "num_ratings": node.get("numRatings"),
            "difficulty": node.get("avgDifficultyRounded"),
            "would_take_again_pct": node.get("wouldTakeAgainPercent"),
            "top_tags": [t["tagName"] for t in top_tags],
            "recent_reviews": recent_reviews,
        })
    return professors


async def get_department_ratings(school_id: str, department: str) -> list:
    """Fetch all professors in a department and return sorted by rating."""
    professors = await search_professor(school_id, department)
    return sorted(professors, key=lambda p: -(p["avg_rating"] or 0))
