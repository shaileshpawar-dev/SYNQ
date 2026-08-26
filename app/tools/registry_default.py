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
from app.tools.github_search import GitHubSearchTool
from app.tools.graph_search import GraphSearchTool
from app.tools.memory_search import MemorySearchTool
from app.tools.python_exec import PythonExecuteTool
from app.tools.registry import ToolRegistry
from app.tools.sql_exec import SQLExecuteTool
from app.tools.vector_search import DocumentationSearchTool, VectorSearchTool
from app.tools.web_search import WebSearchTool


def build_default_registry(retriever: HybridRetriever, graph: GraphStore, memory_store) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(VectorSearchTool(retriever))
    registry.register(DocumentationSearchTool(retriever))
    registry.register(GraphSearchTool(graph))
    registry.register(MemorySearchTool(memory_store))
    registry.register(GitHubSearchTool())
    registry.register(ArxivSearchTool())
    registry.register(WebSearchTool())
    registry.register(CalculatorTool())
    registry.register(PythonExecuteTool())
    registry.register(SQLExecuteTool())
    return registry
