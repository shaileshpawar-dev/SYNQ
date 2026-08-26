"""
LLM adapter interface.

This is the seam called out in the original prototype's README as the
highest-value swap.
  - ClaudeLLM   : real calls to the Anthropic API (ANTHROPIC_API_KEY).
  - BedrockLLM  : real code against boto3's `bedrock-runtime` Messages
                  API (same request/response shape as direct Anthropic,
                  per AWS's documented Bedrock Anthropic integration),
                  selected via LLM_BACKEND=bedrock. **Not execution-
                  verified in this build sandbox** — no
                  bedrock-runtime.*.amazonaws.com endpoint is reachable
                  here and no AWS credentials are configured. Same
                  honesty pattern as the Neo4j adapter: interface and
                  request shape are real, the live call is unverified.
  - StubLLM     : deterministic, zero-dependency fallback so the app
                  still runs end-to-end without either credential set.

The fallback is always clearly labeled in the pipeline trace
(state.reasoning.model_used), never silently passed off as real.
"""

from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod

import anthropic


class LLM(ABC):
    name: str
    last_usage: dict | None = None

    @abstractmethod
    def complete(self, system: str, prompt: str, max_tokens: int = 1500) -> str:
        ...


class ClaudeLLM(LLM):
    """Real calls to the Anthropic API."""

    def __init__(self, model: str | None = None):
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            raise RuntimeError("ANTHROPIC_API_KEY not set")
        self._client = anthropic.Anthropic(api_key=api_key)
        self.model = model or os.environ.get("CLAUDE_MODEL", "claude-sonnet-5")
        self.name = f"claude:{self.model}"

    def complete(self, system: str, prompt: str, max_tokens: int = 1500) -> str:
        resp = self._client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        self.last_usage = {
            "input_tokens": resp.usage.input_tokens,
            "output_tokens": resp.usage.output_tokens,
        }
        return "".join(block.text for block in resp.content if block.type == "text")


class BedrockLLM(LLM):
    """
    AWS Bedrock backend for Claude models — written against boto3's
    documented `invoke_model` request/response shape for Anthropic
    models on Bedrock (the Messages-API-compatible body format).
    Requires standard AWS credential resolution (env vars, ~/.aws,
    or an IAM role — e.g. the ECS task role set up in infra/main.tf).

    NOT execution-verified here: bedrock-runtime endpoints aren't
    reachable from this build sandbox. Verify against a real AWS
    account (`aws bedrock invoke-model` or this class directly) before
    relying on it in production.
    """

    def __init__(self, model_id: str | None = None, region: str | None = None):
        import boto3
        self.model_id = model_id or os.environ.get(
            "BEDROCK_MODEL_ID", "anthropic.claude-sonnet-4-6-v1:0"
        )
        region = region or os.environ.get("AWS_REGION", "ap-south-1")
        self._client = boto3.client("bedrock-runtime", region_name=region)
        self.name = f"bedrock:{self.model_id}"

    def complete(self, system: str, prompt: str, max_tokens: int = 1500) -> str:
        body = json.dumps({
            "anthropic_version": "bedrock-2023-05-31",
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
        })
        resp = self._client.invoke_model(modelId=self.model_id, body=body)
        payload = json.loads(resp["body"].read())
        usage = payload.get("usage", {})
        self.last_usage = {
            "input_tokens": usage.get("input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
        }
        return "".join(block["text"] for block in payload.get("content", []) if block.get("type") == "text")


class StubLLM(LLM):
    """
    Deterministic, zero-dependency fallback. Used automatically when no
    API key is configured, so `docker compose up` / a fresh clone still
    produces a working (if lower-quality) end-to-end run. Every output
    is tagged so it is never confused with a real model response.
    """

    name = "stub:deterministic"

    def complete(self, system: str, prompt: str, max_tokens: int = 1500) -> str:
        self.last_usage = {"input_tokens": 0, "output_tokens": 0}
        return (
            "[STUB LLM — no ANTHROPIC_API_KEY configured, this is not a "
            "real model response]\n\n"
            f"Prompt received ({len(prompt)} chars). Set ANTHROPIC_API_KEY "
            "to get real Claude-generated reasoning here."
        )


def get_llm() -> LLM:
    """Factory — this is the single call site every node should use."""
    backend = os.environ.get("LLM_BACKEND", "anthropic")
    if backend == "bedrock":
        try:
            return BedrockLLM()
        except Exception:
            pass
    elif os.environ.get("ANTHROPIC_API_KEY"):
        try:
            return ClaudeLLM()
        except Exception:
            pass
    return StubLLM()
