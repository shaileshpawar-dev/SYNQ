"""Phase 3, item B: pluggable search providers and an authenticated GitHub
search. Every HTTP call is mocked by monkeypatching the requests call site."""

from __future__ import annotations

import asyncio

import pytest
import requests
from fastapi.testclient import TestClient

from app.tools import search_providers as sp
from app.tools.provider_search import ProviderSearchTool

PROVIDER_ENV = ("SEARCH_PROVIDERS", "SEARXNG_URL", "SEMANTIC_SCHOLAR_API_KEY", "NCBI_API_KEY",
                "TAVILY_API_KEY", "BRAVE_SEARCH_API_KEY", "GITHUB_TOKEN")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in PROVIDER_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sp, "RETRY_DELAY_S", 0)


class _Resp:
    def __init__(self, status: int, body: dict | None = None):
        self.status_code, self._body = status, body or {}

    def json(self):
        return self._body


class _HTTP:
    """Replaces requests.request: returns the queued responses in order and
    records every call."""

    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def __call__(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _mock(monkeypatch, *responses) -> _HTTP:
    http = _HTTP(*responses)
    monkeypatch.setattr(sp.requests, "request", http)
    return http


# --- parsing and request shape ----------------------------------------------------

def test_searxng(monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://searx.local/")
    http = _mock(monkeypatch, _Resp(200, {"results": [
        {"title": "Raft paper", "url": "https://raft.github.io", "content": "Consensus  algorithm"},
        {"title": "no url"}]}))
    hits = sp.SearxngProvider().search("raft", k=5)
    assert [(h.title, h.url, h.snippet, h.provider) for h in hits] == [
        ("Raft paper", "https://raft.github.io", "Consensus algorithm", "searxng")]
    assert http.calls[0]["url"] == "http://searx.local/search"
    assert http.calls[0]["params"] == {"q": "raft", "format": "json"}
    assert http.calls[0]["timeout"] == 10.0


def test_semantic_scholar_sends_key_only_when_set(monkeypatch):
    body = {"data": [{"paperId": "abc", "title": "Raft", "year": 2014, "abstract": "Understandable consensus."}]}
    http = _mock(monkeypatch, _Resp(200, body), _Resp(200, body))
    hit = sp.SemanticScholarProvider().search("raft", k=3)[0]
    assert hit.title == "Raft (2014)" and hit.url == "https://www.semanticscholar.org/paper/abc"
    assert "x-api-key" not in http.calls[0]["headers"]
    monkeypatch.setenv("SEMANTIC_SCHOLAR_API_KEY", "s2-key")
    sp.SemanticScholarProvider().search("raft", k=3)
    assert http.calls[1]["headers"]["x-api-key"] == "s2-key"
    assert http.calls[1]["params"]["limit"] == 3


def test_pubmed_two_calls_and_optional_key(monkeypatch):
    monkeypatch.setenv("NCBI_API_KEY", "ncbi-key")
    http = _mock(monkeypatch,
                 _Resp(200, {"esearchresult": {"idlist": ["111", "222"]}}),
                 _Resp(200, {"result": {"111": {"title": "Statins and LDL", "fulljournalname": "Lancet",
                                                 "pubdate": "2020"},
                                        "222": {}}}))
    hits = sp.PubMedProvider().search("statins", k=2)
    assert [(h.title, h.url, h.snippet) for h in hits] == [
        ("Statins and LDL", "https://pubmed.ncbi.nlm.nih.gov/111/", "Lancet, 2020")]
    assert http.calls[0]["params"]["api_key"] == "ncbi-key"
    assert http.calls[1]["params"]["id"] == "111,222"


def test_pubmed_no_ids_makes_one_call(monkeypatch):
    http = _mock(monkeypatch, _Resp(200, {"esearchresult": {"idlist": []}}))
    assert sp.PubMedProvider().search("nothing") == []
    assert len(http.calls) == 1


def test_tavily(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-key")
    http = _mock(monkeypatch, _Resp(200, {"results": [{"title": "T", "url": "https://t.example", "content": "c"}]}))
    assert sp.TavilyProvider().search("q", k=2)[0].provider == "tavily"
    call = http.calls[0]
    assert call["method"] == "POST" and call["json"] == {"query": "q", "max_results": 2}
    assert call["headers"]["Authorization"] == "Bearer tvly-key"


def test_brave(monkeypatch):
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "brave-key")
    http = _mock(monkeypatch, _Resp(200, {"web": {"results": [
        {"title": "B", "url": "https://b.example", "description": "d"}]}}))
    assert sp.BraveProvider().search("q", k=4)[0].snippet == "d"
    assert http.calls[0]["headers"]["X-Subscription-Token"] == "brave-key"
    assert http.calls[0]["params"] == {"q": "q", "count": 4}


# --- retries ------------------------------------------------------------------------

def test_retries_once_on_5xx(monkeypatch):
    http = _mock(monkeypatch, _Resp(503), _Resp(200, {"ok": 1}))
    assert sp.http_json("GET", "https://x.example/a") == {"ok": 1}
    assert len(http.calls) == 2


def test_retries_once_on_timeout_and_connection_error(monkeypatch):
    http = _mock(monkeypatch, requests.Timeout("slow"), _Resp(200, {"ok": 1}))
    assert sp.http_json("GET", "https://x.example/a") == {"ok": 1}
    http = _mock(monkeypatch, requests.ConnectionError("down"), requests.ConnectionError("down"))
    with pytest.raises(sp.ProviderError, match="after a retry"):
        sp.http_json("GET", "https://x.example/a")
    assert len(http.calls) == 2


def test_gives_up_after_two_5xx(monkeypatch):
    http = _mock(monkeypatch, _Resp(500), _Resp(502))
    with pytest.raises(sp.ProviderError, match="502"):
        sp.http_json("GET", "https://x.example/a")
    assert len(http.calls) == 2


@pytest.mark.parametrize("status", [400, 401, 403, 404, 429])
def test_no_retry_on_4xx(monkeypatch, status):
    http = _mock(monkeypatch, _Resp(status), _Resp(200))
    with pytest.raises(sp.ProviderError, match=str(status)):
        sp.http_json("GET", "https://x.example/a")
    assert len(http.calls) == 1


# --- enabling -----------------------------------------------------------------------

def test_missing_key_or_url_skips_with_a_notice_never_an_error(monkeypatch, caplog):
    monkeypatch.setenv("SEARCH_PROVIDERS", "tavily, brave,searxng,semantic_scholar,pubmed,bogus,pubmed")
    with caplog.at_level("INFO"):
        enabled, skipped = sp.configured_providers()
    assert [p.name for p in enabled] == ["semantic_scholar", "pubmed"]  # keyless ones work
    assert skipped == {"tavily": "TAVILY_API_KEY is not set", "brave": "BRAVE_SEARCH_API_KEY is not set",
                       "searxng": "SEARXNG_URL is not set", "bogus": "unknown provider"}
    assert "tavily skipped" in caplog.text


def test_nothing_enabled_by_default():
    assert sp.configured_providers() == ([], {})


def test_one_failing_provider_does_not_fail_the_others(monkeypatch):
    monkeypatch.setenv("SEARCH_PROVIDERS", "semantic_scholar,tavily")
    monkeypatch.setenv("TAVILY_API_KEY", "k")

    def fake(method, url, **kwargs):
        if "semanticscholar" in url:
            return _Resp(404)
        return _Resp(200, {"results": [{"title": "T", "url": "https://t.example", "content": "c"}]})
    monkeypatch.setattr(sp.requests, "request", fake)
    out = asyncio.run(ProviderSearchTool().run({"query": "q"}))
    assert [h.provider for h in out.hits] == ["tavily"]
    assert "404" in out.errors["semantic_scholar"]


# --- through the pipeline --------------------------------------------------------------

def test_provider_results_become_evidence_and_are_relevance_filtered(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SEARCH_PROVIDERS", "tavily")
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    monkeypatch.setattr(sp.requests, "request", lambda *a, **k: _Resp(200, {"results": [
        {"title": "Kubernetes autoscaling guide", "url": "https://k8s.example/hpa",
         "content": "The Kubernetes horizontal pod autoscaler scales replicas on CPU load."},
        {"title": "Sourdough starter tips", "url": "https://bread.example", "content": "Feed it daily."},
    ]}))
    from app.core.graph import run_pipeline
    state = run_pipeline("What is the latest research on Kubernetes autoscaling?", user_id="b")
    evidence = [e for evs in state.fused_knowledge.clusters.values() for e in evs]
    assert [(e.source, e.source_detail) for e in evidence if e.source == "tavily"] == [
        ("tavily", "https://k8s.example/hpa")]
    assert any(t.tool_name == "provider_search" and t.success for t in state.tool_calls)


def test_no_provider_tool_call_when_none_enabled(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from app.core.graph import run_pipeline
    state = run_pipeline("What is the latest research on Kubernetes autoscaling?", user_id="b")
    assert not any(t.tool_name == "provider_search" for t in state.tool_calls)


# --- GitHub token -------------------------------------------------------------------------

def _github_headers(monkeypatch) -> dict:
    from app.tools import github_search
    seen = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        seen.update(headers)
        return _Resp(200, {"items": []})
    monkeypatch.setattr(github_search.requests, "get", fake_get)
    asyncio.run(github_search.GitHubSearchTool().run({"query": "raft"}))
    return seen


def test_github_search_is_unauthenticated_without_a_token(monkeypatch):
    assert "Authorization" not in _github_headers(monkeypatch)


def test_github_search_uses_github_token(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")
    assert _github_headers(monkeypatch)["Authorization"] == "Bearer ghp_test"


# --- /health ------------------------------------------------------------------------------

def test_health_lists_providers_without_network_or_secrets(monkeypatch):
    monkeypatch.setenv("SEARCH_PROVIDERS", "pubmed,tavily,brave")
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "brave-secret-value")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secret_value")

    def no_network(*a, **k):
        raise AssertionError("/health must not call a provider")
    monkeypatch.setattr(sp.requests, "request", no_network)
    from app.api.main import app
    resp = TestClient(app).get("/health")
    providers = resp.json()["search_providers"]
    assert providers == {"enabled": ["pubmed", "brave"], "skipped": {"tavily": "TAVILY_API_KEY is not set"},
                         "github_authenticated": True}
    assert "brave-secret-value" not in resp.text and "ghp_secret_value" not in resp.text


# --- configuration is documented everywhere ---------------------------------------------

NEW_VARS = ("SEARCH_PROVIDERS", "SEARXNG_URL", "SEMANTIC_SCHOLAR_API_KEY", "NCBI_API_KEY",
            "TAVILY_API_KEY", "BRAVE_SEARCH_API_KEY", "GITHUB_TOKEN")


def _read(*parts):
    import os
    with open(os.path.join(os.path.dirname(os.path.dirname(__file__)), *parts), encoding="utf-8") as f:
        return f.read()


@pytest.mark.parametrize("name", NEW_VARS)
def test_new_variable_is_documented_and_wired(name):
    assert f"\n{name}=\n" in _read(".env.example")  # documented, shipped blank
    assert f"`{name}`" in _read("README.md")
    assert f"{name}=${{{name}:-}}" in _read("docker-compose.yml")
    tf = _read("infra", "main.tf")
    assert f'variable "{name.lower()}"' in tf and f'"{name}"' in tf


@pytest.mark.parametrize("name", ["github_token", "semantic_scholar_api_key", "ncbi_api_key",
                                  "tavily_api_key", "brave_search_api_key"])
def test_provider_keys_are_sensitive_optional_and_injected_only_when_set(name):
    import re
    tf = _read("infra", "main.tf")
    body = re.search(rf'variable "{name}" \{{\n(.*?)\n\}}', tf, re.S).group(1)
    assert "sensitive   = true" in body and 'default     = ""' in body
    assert f"enabled = nonsensitive(var.{name} != \"\")" in tf
    assert "for_each = local.enabled_optional_secrets" in tf
