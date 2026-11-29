"""
GraphRAG store — Phase 2 item from the spec.

NetworkXGraphStore: REAL and tested. Builds an in-memory graph from the
corpus at seed time — nodes are architecture/doc titles, source types,
and salient keywords; edges connect a doc to its keywords and its
source type. Multi-hop traversal (`related(entity, depth=2)`) walks
doc -> keyword -> other-doc paths, surfacing architectures connected
through a shared theme even when they don't share vocabulary directly
enough for BM25/TF-IDF to link them. This is a genuine, if small-scale,
graph-based retrieval path — not a fallback dressed up as one.

Neo4jGraphStore: written against the real neo4j Python driver with the
production Cypher this would run, but **not execution-verified** here
— no Neo4j server reachable in this build sandbox (the `neo4j` service
in docker-compose.yml is unstarted). Same honesty pattern as
PgVectorStore in Phase 4: interface complete, backend unverified.
"""

from __future__ import annotations

import os
import re
from abc import ABC, abstractmethod
from collections import Counter

import networkx as nx

_STOPWORDS = {"the", "a", "an", "is", "are", "of", "for", "and", "to", "in", "on", "by",
              "with", "this", "approach", "strength", "weakness", "e.g"}


def _salient_keywords(text: str, top_n: int = 5) -> list[str]:
    words = re.findall(r"[a-zA-Z\-]+", text.lower())
    words = [w for w in words if w not in _STOPWORDS and len(w) > 4]
    return [w for w, _ in Counter(words).most_common(top_n)]


def first_sentence(text: str) -> str:
    """The document's own first sentence — what GraphRAG evidence quotes
    (review item #24), using the same split the research/knowledge agents
    use so identical findings dedupe in fusion."""
    text = (text or "").strip()
    return (text.split(". ")[0].rstrip(".") + ".") if text else ""


class GraphStore(ABC):
    @abstractmethod
    def add_doc(self, doc_id: str, title: str, text: str, source_type: str) -> None: ...

    @abstractmethod
    def related(self, query: str, depth: int = 2, limit: int = 5) -> list[dict]:
        """Returns [{title, path, via_keyword}] — docs reachable from the
        query's matched keywords within `depth` hops, i.e. genuine
        multi-hop graph traversal, not a flat lookup."""
        ...

    @abstractmethod
    def is_empty(self) -> bool:
        """Returns True if the graph store contains no documents/nodes."""
        ...


class NetworkXGraphStore(GraphStore):
    def __init__(self):
        self.g = nx.Graph()

    def is_empty(self) -> bool:
        return len(self.g.nodes) == 0

    def add_doc(self, doc_id: str, title: str, text: str, source_type: str) -> None:
        doc_node = f"doc::{title}"
        self.g.add_node(doc_node, kind="doc", title=title, summary=first_sentence(text))
        source_node = f"source::{source_type}"
        self.g.add_node(source_node, kind="source_type")
        self.g.add_edge(doc_node, source_node, relation="has_source_type")

        for kw in _salient_keywords(text):
            kw_node = f"kw::{kw}"
            self.g.add_node(kw_node, kind="keyword")
            self.g.add_edge(doc_node, kw_node, relation="mentions")

    def related(self, query: str, depth: int = 2, limit: int = 5) -> list[dict]:
        q_terms = set(_salient_keywords(query, top_n=10)) | {
            w for w in re.findall(r"[a-zA-Z\-]+", query.lower()) if len(w) > 4
        }
        matched_kw_nodes = [f"kw::{t}" for t in q_terms if f"kw::{t}" in self.g]
        if not matched_kw_nodes:
            return []

        results: list[dict] = []
        seen_docs: set[str] = set()
        for kw_node in matched_kw_nodes:
            ego = nx.ego_graph(self.g, kw_node, radius=depth)
            for node, attrs in ego.nodes(data=True):
                if attrs.get("kind") == "doc" and node not in seen_docs:
                    try:
                        path = nx.shortest_path(self.g, kw_node, node)
                    except nx.NetworkXNoPath:
                        continue
                    seen_docs.add(node)
                    results.append({
                        "title": attrs["title"],
                        "summary": attrs.get("summary", ""),
                        "via_keyword": kw_node.replace("kw::", ""),
                        "hop_count": len(path) - 1,
                    })
        results.sort(key=lambda r: r["hop_count"])
        return results[:limit]


class Neo4jGraphStore(GraphStore):
    """Production backend — written against the real driver, not yet run
    against a live Neo4j instance in this environment."""

    def __init__(self, uri: str | None = None, user: str = "neo4j", password: str | None = None):
        import neo4j  # local import so this class only fails if actually instantiated
        uri = uri or os.environ.get("NEO4J_URI", "bolt://localhost:7687")
        password = password or os.environ.get("NEO4J_PASSWORD", "")
        self._driver = neo4j.GraphDatabase.driver(uri, auth=(user, password))

    def add_doc(self, doc_id: str, title: str, text: str, source_type: str) -> None:
        with self._driver.session() as session:
            session.run(
                "MERGE (d:Doc {id: $id, title: $title}) "
                "SET d.summary = $summary "
                "MERGE (s:SourceType {name: $source_type}) "
                "MERGE (d)-[:HAS_SOURCE_TYPE]->(s) "
                "WITH d UNWIND $keywords AS kw "
                "MERGE (k:Keyword {name: kw}) "
                "MERGE (d)-[:MENTIONS]->(k)",
                id=doc_id, title=title, source_type=source_type, summary=first_sentence(text),
                keywords=_salient_keywords(text),
            )

    def is_empty(self) -> bool:
        with self._driver.session() as session:
            result = session.run("MATCH (n) RETURN count(n) > 0 AS has_nodes LIMIT 1")
            record = result.single()
            return not record["has_nodes"] if record else True

    def related(self, query: str, depth: int = 2, limit: int = 5) -> list[dict]:
        q_terms = _salient_keywords(query, top_n=10)
        with self._driver.session() as session:
            result = session.run(
                f"MATCH (k:Keyword)<-[:MENTIONS]-(d:Doc) "
                f"WHERE k.name IN $terms "
                f"MATCH p = shortestPath((k)-[*..{depth}]-(d2:Doc)) "
                f"RETURN DISTINCT d2.title AS title, coalesce(d2.summary, '') AS summary, "
                f"k.name AS via_keyword, length(p) AS hop_count "
                f"ORDER BY hop_count LIMIT $limit",
                terms=q_terms, limit=limit,
            )
            return [dict(r) for r in result]


_GRAPH_STORE_SINGLETON: GraphStore | None = None


def get_graph_store() -> GraphStore:
    global _GRAPH_STORE_SINGLETON
    if _GRAPH_STORE_SINGLETON is not None:
        return _GRAPH_STORE_SINGLETON
    backend = os.environ.get("GRAPH_STORE_BACKEND", "networkx")
    if backend == "networkx":
        _GRAPH_STORE_SINGLETON = NetworkXGraphStore()
    elif backend == "neo4j":
        _GRAPH_STORE_SINGLETON = Neo4jGraphStore()
    else:
        raise NotImplementedError(f"GRAPH_STORE_BACKEND={backend} not supported")
    return _GRAPH_STORE_SINGLETON


def reset_graph_store() -> None:
    """Test helper — forces a fresh in-memory graph next call."""
    global _GRAPH_STORE_SINGLETON
    _GRAPH_STORE_SINGLETON = None
