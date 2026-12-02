"""
Pluggable search providers (Phase 3, item B).

Each provider turns a query into a list of SearchHit (title, url, snippet).
Enabled with SEARCH_PROVIDERS, a comma-separated list of names:

  searxng           SEARXNG_URL (a self-hosted SearXNG with JSON output on)
  semantic_scholar  optional SEMANTIC_SCHOLAR_API_KEY (higher rate limit)
  pubmed            optional NCBI_API_KEY (higher rate limit)
  tavily            TAVILY_API_KEY
  brave             BRAVE_SEARCH_API_KEY

A provider whose required key or URL is missing is skipped with a logged
notice, never an error. Every HTTP call has a 10 s timeout and is retried
once on a 5xx, a timeout or a connection error; a 4xx is not retried.
Building the list makes no network call, so /health can report it.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import asdict, dataclass

import requests

logger = logging.getLogger(__name__)

HTTP_TIMEOUT_S = 10.0
RETRY_DELAY_S = 0.5
USER_AGENT = "synq-research-engine"


@dataclass(frozen=True)
class SearchHit:
    title: str
    url: str
    snippet: str
    provider: str

    def to_dict(self) -> dict:
        return asdict(self)


class ProviderError(Exception):
    """A provider call failed (after its retry, when one applies)."""


def http_json(method: str, url: str, *, params: dict | None = None, headers: dict | None = None,
              json_body: dict | None = None) -> dict:
    """One HTTP call returning parsed JSON. Retries once on 5xx, timeout or
    connection error; never on 4xx."""
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})}
    last: Exception | None = None
    for attempt in (1, 2):
        try:
            resp = requests.request(method, url, params=params, headers=headers, json=json_body,
                                    timeout=HTTP_TIMEOUT_S)
        except (requests.Timeout, requests.ConnectionError) as e:
            last = e
        else:
            if resp.status_code < 400:
                return resp.json()
            if resp.status_code < 500:
                raise ProviderError(f"HTTP {resp.status_code} from {_host(url)}")
            last = ProviderError(f"HTTP {resp.status_code} from {_host(url)}")
        if attempt == 1:
            time.sleep(RETRY_DELAY_S)
    # Our own ProviderError messages hold only the host and status. For a
    # requests exception, only its type: its message embeds the full URL with
    # the query string, which for PubMed carries api_key (self-review finding 5).
    detail = str(last) if isinstance(last, ProviderError) else type(last).__name__
    raise ProviderError(f"{_host(url)} failed after a retry: {detail}")


def _host(url: str) -> str:
    """Host (and port) only: no userinfo, path or query string."""
    host = url.split("/")[2] if "://" in url else url.split("/")[0]
    return host.rsplit("@", 1)[-1]


def _clip(text: str | None, n: int = 300) -> str:
    return " ".join((text or "").split())[:n]


class SearchProvider:
    name: str = ""
    required_env: str | None = None  # the env var without which the provider is skipped

    def missing_config(self) -> str | None:
        if self.required_env and not os.environ.get(self.required_env, "").strip():
            return f"{self.required_env} is not set"
        return None

    def search(self, query: str, k: int = 5) -> list[SearchHit]:
        raise NotImplementedError


class SearxngProvider(SearchProvider):
    name = "searxng"
    required_env = "SEARXNG_URL"

    def search(self, query: str, k: int = 5) -> list[SearchHit]:
        base = os.environ["SEARXNG_URL"].strip().rstrip("/")
        data = http_json("GET", f"{base}/search", params={"q": query, "format": "json"})
        return [SearchHit(_clip(r.get("title"), 200), r.get("url", ""), _clip(r.get("content")), self.name)
                for r in (data.get("results") or [])[:k] if r.get("url")]


class SemanticScholarProvider(SearchProvider):
    name = "semantic_scholar"
    URL = "https://api.semanticscholar.org/graph/v1/paper/search"

    def search(self, query: str, k: int = 5) -> list[SearchHit]:
        key = os.environ.get("SEMANTIC_SCHOLAR_API_KEY", "").strip()
        data = http_json("GET", self.URL, params={"query": query, "limit": k, "fields": "title,url,abstract,year"},
                         headers={"x-api-key": key} if key else None)
        hits = []
        for p in (data.get("data") or [])[:k]:
            url = p.get("url") or (f"https://www.semanticscholar.org/paper/{p['paperId']}" if p.get("paperId") else "")
            if url:
                year = f" ({p['year']})" if p.get("year") else ""
                hits.append(SearchHit(_clip(p.get("title"), 200) + year, url, _clip(p.get("abstract")), self.name))
        return hits


class PubMedProvider(SearchProvider):
    name = "pubmed"
    BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

    def search(self, query: str, k: int = 5) -> list[SearchHit]:
        key = os.environ.get("NCBI_API_KEY", "").strip()
        extra = {"api_key": key} if key else {}
        ids = (http_json("GET", f"{self.BASE}/esearch.fcgi",
                         params={"db": "pubmed", "term": query, "retmax": k, "retmode": "json", **extra})
               .get("esearchresult", {}).get("idlist", []))[:k]
        if not ids:
            return []
        summary = http_json("GET", f"{self.BASE}/esummary.fcgi",
                            params={"db": "pubmed", "id": ",".join(ids), "retmode": "json", **extra}).get("result", {})
        hits = []
        for pmid in ids:
            doc = summary.get(pmid) or {}
            if doc.get("title"):
                meta = ", ".join(x for x in (doc.get("fulljournalname") or doc.get("source"), doc.get("pubdate")) if x)
                hits.append(SearchHit(_clip(doc["title"], 200), f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                                      _clip(meta), self.name))
        return hits


class TavilyProvider(SearchProvider):
    name = "tavily"
    required_env = "TAVILY_API_KEY"
    URL = "https://api.tavily.com/search"

    def search(self, query: str, k: int = 5) -> list[SearchHit]:
        data = http_json("POST", self.URL, json_body={"query": query, "max_results": k},
                         headers={"Authorization": f"Bearer {os.environ['TAVILY_API_KEY'].strip()}"})
        return [SearchHit(_clip(r.get("title"), 200), r.get("url", ""), _clip(r.get("content")), self.name)
                for r in (data.get("results") or [])[:k] if r.get("url")]


class BraveProvider(SearchProvider):
    name = "brave"
    required_env = "BRAVE_SEARCH_API_KEY"
    URL = "https://api.search.brave.com/res/v1/web/search"

    def search(self, query: str, k: int = 5) -> list[SearchHit]:
        data = http_json("GET", self.URL, params={"q": query, "count": k},
                         headers={"X-Subscription-Token": os.environ["BRAVE_SEARCH_API_KEY"].strip()})
        results = (data.get("web") or {}).get("results") or []
        return [SearchHit(_clip(r.get("title"), 200), r.get("url", ""), _clip(r.get("description")), self.name)
                for r in results[:k] if r.get("url")]


PROVIDERS: dict[str, type[SearchProvider]] = {
    p.name: p for p in (SearxngProvider, SemanticScholarProvider, PubMedProvider, TavilyProvider, BraveProvider)
}


def requested_provider_names() -> list[str]:
    raw = os.environ.get("SEARCH_PROVIDERS", "")
    names = []
    for name in (n.strip().lower() for n in raw.split(",")):
        if name and name not in names:
            names.append(name)
    return names


def configured_providers() -> tuple[list[SearchProvider], dict[str, str]]:
    """(enabled providers, {skipped name: reason}). No network calls."""
    enabled, skipped = [], {}
    for name in requested_provider_names():
        cls = PROVIDERS.get(name)
        if cls is None:
            skipped[name] = "unknown provider"
            continue
        provider = cls()
        missing = provider.missing_config()
        if missing:
            skipped[name] = missing
        else:
            enabled.append(provider)
    for name, reason in skipped.items():
        logger.info("search provider %s skipped: %s", name, reason)
    return enabled, skipped


def describe_providers() -> dict:
    enabled, skipped = configured_providers()
    return {"enabled": [p.name for p in enabled], "skipped": skipped,
            "github_authenticated": bool(os.environ.get("GITHUB_TOKEN", "").strip())}
