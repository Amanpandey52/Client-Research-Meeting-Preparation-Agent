import os
import threading
from functools import lru_cache
import requests
import re
from urllib.parse import urlparse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from bs4 import BeautifulSoup
from .security import safe_get


def relevant_passage(text: str, company_name: str, limit: int = 1200) -> str:
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", text) if len(part.strip()) > 35]
    terms = {word.lower() for word in re.findall(r"[a-zA-Z]{4,}", company_name)} | {"business", "company", "product", "service", "strategy", "artificial", "intelligence", "technology", "customer", "market", "revenue", "operations", "digital"}
    ranked = sorted(enumerate(sentences), key=lambda pair: (-sum(term in pair[1].lower() for term in terms), pair[0]))
    selected, total = [], 0
    for _, sentence in ranked:
        if total + len(sentence) + 1 <= limit:
            selected.append(sentence)
            total += len(sentence) + 1
    return " ".join(selected)[:limit]


def deduplicate_sources(items, client_url):
    client_domain = (urlparse(client_url).hostname or "").lower().removeprefix("www.")
    unique, seen, domains = [], set(), {}
    locale = re.compile(r"^(?:[a-z]{2}(?:-[a-z]{2})?|global|international)$", re.I)
    for item in items:
        url = (item.get("url") or "").split("#")[0].rstrip("/")
        if not url:
            continue
        parsed = urlparse(url)
        domain = (parsed.hostname or "").lower().removeprefix("www.")
        parts = [part for part in parsed.path.split("/") if part]
        parts = [part for part in parts if not locale.match(part)]
        title_key = re.sub(r"[^a-z0-9]+", " ", item.get("title", "").lower()).strip()
        fingerprint = (domain, "/".join(parts).lower(), title_key)
        if fingerprint in seen:
            continue
        if domain != client_domain and domains.get(domain, 0) >= 2:
            continue
        seen.add(fingerprint)
        domains[domain] = domains.get(domain, 0) + 1
        item["url"] = url
        unique.append(item)
    return unique


# Set inside the cached functions so each thread knows whether its own call hit
# the network (cache_info() counters are shared between parallel threads).
_network_call = threading.local()


@lru_cache(maxsize=256)
def _cached_tavily_search(api_key, query, topic, max_results):
    _network_call.made = True
    response = requests.post(
        "https://api.tavily.com/search",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"query": query, "topic": topic, "search_depth": "basic", "max_results": max_results, "include_usage": True},
        timeout=20,
    )
    response.raise_for_status()
    return response.json()


@lru_cache(maxsize=128)
def _cached_tavily_extract(api_key, url):
    _network_call.made = True
    response = requests.post(
        "https://api.tavily.com/extract",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"urls": [url], "include_images": False, "include_usage": True},
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    results = payload.get("results", [])
    content = (results[0].get("raw_content") or results[0].get("content")) if results else None
    credits = int((payload.get("usage") or {}).get("credits", 0))
    return content, credits


@lru_cache(maxsize=256)
def _cached_ddgs_search(query, max_results):
    from ddgs import DDGS
    from ddgs.exceptions import DDGSException
    # ddgs 9.5 pins dated browser versions; newer primp builds may only
    # support family names. Pick a valid family profile for this runtime.
    try:
        import primp
        from ddgs.http_client import HttpClient
        for profile in ("chrome", "edge", "firefox", "safari"):
            try:
                primp.Client(impersonate=profile)
                HttpClient._impersonates = (profile,)
                break
            except Exception:
                continue
    except Exception:
        pass
    try:
        results = DDGS().text(query, max_results=max_results)
    except DDGSException as exc:
        # Some ddgs backends time out or reject the request. A failed search is
        # an empty result, allowing remaining research and honest incomplete UI.
        return ()
    return tuple({"title": r.get("title", ""), "url": r.get("href", ""), "snippet": r.get("body", ""), "date": r.get("date")} for r in results)


@lru_cache(maxsize=128)
def _cached_extract_page(url: str, limit: int = 5000) -> str:
    response = safe_get(requests, url, headers={"User-Agent": "ClientResearchMVP/1.0"})
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    for element in soup(["script", "style", "noscript", "svg", "iframe"]):
        element.decompose()
    for element in soup(["nav", "footer", "header", "aside"]):
        element.decompose()
    for element in soup.select(".cookie, .cookies, [id*=cookie], [class*=cookie], [aria-label*=cookie]"):
        element.decompose()
    return " ".join(soup.stripped_strings)[:limit]


def extract_page(url: str, limit: int = 5000) -> str:
    """Cache page extracts in-process during development."""
    return _cached_extract_page(url, limit)


class SearchProvider:
    def __init__(self, tavily_api_key=None, max_searches=15, max_pages=20):
        self.tavily_api_key = tavily_api_key or os.getenv("TAVILY_API_KEY", "")
        self.max_searches = max_searches
        self.max_pages = max_pages
        self.search_count = 0
        self.pages_extracted = 0
        self.pages_attempted = 0
        self.tavily_credits_used = 0
        self.tavily_calls = 0
        self._cache = {}
        # Searches and page extracts run in parallel threads; guard counters and limits.
        self._lock = threading.Lock()

    def extract(self, url: str, limit: int = 5000):
        with self._lock:
            if self.pages_attempted >= self.max_pages:
                raise RuntimeError(f"Report limit reached ({self.max_pages} extracted pages)")
            self.pages_attempted += 1
        result = None
        if self.tavily_api_key:
            try:
                _network_call.made = False
                result, credits = _cached_tavily_extract(self.tavily_api_key, url)
                if _network_call.made:
                    with self._lock:
                        self.tavily_credits_used += credits
            except requests.RequestException:
                result = None
        if not result:
            result = extract_page(url, limit)
        if result:
            with self._lock:
                self.pages_extracted += 1
        return " ".join(str(result).split())[:limit]

    def _ddgs_search(self, query, max_results):
        return list(_cached_ddgs_search(query, max_results))

    def search(self, query: str, max_results: int = 5, topic="general"):
        cache_key = (query, topic)
        with self._lock:
            if cache_key in self._cache:
                return self._cache[cache_key][:max_results]
            if self.search_count >= self.max_searches:
                raise RuntimeError(f"Report limit reached ({self.max_searches} searches)")
            self.search_count += 1
        rows = None
        if self.tavily_api_key:
            _network_call.made = False
            try:
                payload = _cached_tavily_search(self.tavily_api_key, query, topic, max_results)
                if _network_call.made:
                    with self._lock:
                        self.tavily_calls += 1
                        self.tavily_credits_used += int((payload.get("usage") or {}).get("credits", 1))
                rows = [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("content", ""), "date": r.get("published_date")} for r in payload.get("results", [])]
            except requests.RequestException:
                # Includes Tavily 402/429/432 credit or quota refusals; switch providers.
                if getattr(_network_call, "made", False):
                    with self._lock:
                        self.tavily_calls += 1
                rows = self._ddgs_search(query, max_results)
        else:
            rows = self._ddgs_search(query, max_results)
        with self._lock:
            self._cache[cache_key] = rows
        return rows[:max_results]

    def search_metrics(self):
        return {"tavily_credits_used": self.tavily_credits_used, "tavily_searches": self.tavily_calls,
                "total_searches": self.search_count, "pages_extracted": self.pages_extracted, "pages_attempted": self.pages_attempted}
