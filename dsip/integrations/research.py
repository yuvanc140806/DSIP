import os
import json
from typing import List

import requests


def tavily_search(query: str, max_results: int = 5) -> List[str]:
    api_key = os.getenv("TAVILY_API_KEY")
    if not api_key:
        return []
    try:
        resp = requests.post(
            "https://api.tavily.com/search",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            data=json.dumps({"query": query, "max_results": max_results}),
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json()
        results = data.get("results") or data.get("answers") or []
        out = []
        for r in results:
            if isinstance(r, dict):
                snippet = r.get("content") or r.get("snippet") or r.get("title")
                if snippet:
                    out.append(str(snippet))
            elif isinstance(r, str):
                out.append(r)
        return out[:max_results]
    except Exception:
        return []


def wikipedia_search(query: str, max_results: int = 5) -> List[str]:
    try:
        s = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "format": "json",
                "utf8": 1,
                "srlimit": max_results,
            },
            timeout=20,
        )
        s.raise_for_status()
        data = s.json()
        out = []
        for item in data.get("query", {}).get("search", []):
            snippet = item.get("snippet") or item.get("title")
            if snippet:
                # Wikipedia returns HTML snippets; strip tags crudely
                text = snippet.replace("<span class=\"searchmatch\">", "").replace("</span>", "")
                out.append(text)
        return out[:max_results]
    except Exception:
        return []


def research(query: str, max_results: int = 5) -> List[str]:
    results = tavily_search(query, max_results=max_results)
    if results:
        return results
    return wikipedia_search(query, max_results=max_results)
