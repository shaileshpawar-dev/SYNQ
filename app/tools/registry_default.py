"""
build_default_registry — SYNQ Phase 1.

Assembles a fresh ToolRegistry for one pipeline run, wiring each tool
to the already-existing store/graph/memory singletons (unchanged —
this file only wires dependencies, it doesn't change how those
adapters work). Built once per run in graph.py:node_run_agents so
ToolRegistry.call_log only ever contains this run's tool calls.
"""

from __future__ import annotations

from app.adapters.graph_store import GraphStore
from app.core.hybrid_search import HybridRetriever
from app.tools.arxiv_search import ArxivSearchTool
from app.tools.calculator import CalculatorTool
from app.tools.document_search import DocumentSearchTool
from app.tools.github_search import GitHubSearchTool
from app.tools.graph_search import GraphSearchTool
from app.tools.memory_search import MemorySearchTool
from app.tools.provider_search import ProviderSearchTool
from app.tools.registry import ToolRegistry
from app.tools.sql_exec import SQLExecuteTool
from app.tools.vector_search import DocumentationSearchTool, VectorSearchTool
from app.tools.web_search import WebSearchTool


def build_default_registry(retriever: HybridRetriever, graph: GraphStore, memory_store,
                           user_id: str = "anonymous", document_store=None) -> ToolRegistry:
    registry = ToolRegistry()
    # Phase 3 (C): bound to this run's user; see app/tools/document_search.py.
    registry.register(DocumentSearchTool(user_id, document_store))
    registry.register(VectorSearchTool(retriever))
    registry.register(DocumentationSearchTool(retriever))
    registry.register(GraphSearchTool(graph))
    registry.register(MemorySearchTool(memory_store))
    registry.register(GitHubSearchTool())
    registry.register(ArxivSearchTool())
    registry.register(WebSearchTool())
    registry.register(ProviderSearchTool())
    registry.register(CalculatorTool())
    # python_execute (app/tools/python_exec.py) is deliberately NOT
    # registered (review item #21): its language-level checks were shown
    # to be bypassable (allowlisted modules re-export `sys`; generator
    # frames reach the runner's globals), and no agent uses it. Re-register
    # it only behind a real OS-level sandbox (container/seccomp/no network).
    registry.register(SQLExecuteTool())
    return registry
