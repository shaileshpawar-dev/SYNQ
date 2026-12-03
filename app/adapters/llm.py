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
  - GeminiLLM   : real code against Google's current official SDK
                  (`google-genai`, imported as `from google import
                  genai` — the package that superseded the deprecated
                  `google-generativeai` client), selected via
                  LLM_BACKEND=gemini. **Live-execution-verified**: a
                  real request with a real GEMINI_API_KEY succeeded
                  both as a direct adapter call and through a full
                  POST /research run in the built Docker image (see
                  README "LLM providers"). Ships with GeminiLLM's own
                  postmortem: the original default model,
                  "gemini-2.5-flash", turned out to already be
                  deprecated for new API keys — fixed to
                  "gemini-3.6-flash" after confirming that one works.
  - StubLLM     : deterministic, zero-dependency fallback so the app
                  still runs end-to-end without any credential set.

The fallback is always clearly labeled in the pipeline trace
(state.reasoning.model_used), never silently passed off as real.
"""

from __future__ import annotations

import json
import os
import time
from abc import ABC, abstractmethod

import anthropic


class LLM(ABC):
    name: str
    last_usage: dict | None = None

    def _record_usage(self, input_tokens: int, output_tokens: int) -> dict:
        """Every provider's complete() calls this instead of setting
        last_usage directly. last_usage's existing behavior/shape is
        unchanged (still just the most recent call) — this additionally
        appends to call_log, a running list of every complete() call
        this instance has made, in order. That's what makes cumulative
        accounting possible for a run with multiple LLM calls (Tree-of-
        Thoughts branches + Debate all reuse one LLM instance) without
        changing the complete() interface itself or any existing caller
        of last_usage."""
        usage = {"input_tokens": input_tokens, "output_tokens": output_tokens}
        self.last_usage = usage
        if not hasattr(self, "call_log"):
            self.call_log: list[dict] = []
        self.call_log.append(usage)
        return usage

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
        self._record_usage(resp.usage.input_tokens, resp.usage.output_tokens)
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
        # Newer Claude models on Bedrock (e.g. Sonnet 4.6) are
        # INFERENCE_PROFILE-only in this account/region — invoke_model
        # against the bare foundation-model id ("anthropic.claude-sonnet-
        # 4-6-v1:0") returns ValidationException: "The provided model
        # identifier is invalid." The inference-profile id routes to the
        # same model; confirmed via `aws bedrock get-inference-profile`
        # against a real account. See infra/main.tf's airw_bedrock_invoke
        # IAM policy for the matching inference-profile resource grant.
        self.model_id = model_id or os.environ.get(
            "BEDROCK_MODEL_ID", "global.anthropic.claude-sonnet-4-6"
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
        self._record_usage(usage.get("input_tokens", 0), usage.get("output_tokens", 0))
        return "".join(block["text"] for block in payload.get("content", []) if block.get("type") == "text")


class GeminiLLM(LLM):
    """
    Google Gemini backend — written against the current official SDK,
    `google-genai` (NOT the deprecated `google-generativeai` package),
    using its current non-deprecated interface:
    `client.models.generate_content(...)` with a `GenerateContentConfig`
    for system_instruction/max_output_tokens, and the response's `.text`
    convenience property.

    **Live-execution-verified**: a real request against the live Gemini
    API, with a real key, succeeded — see README "LLM providers" for
    the verification note and date. Request/response shape was also
    checked against the real installed SDK (google-genai==2.20.0) —
    field names (system_instruction, max_output_tokens,
    usage_metadata.prompt_token_count/.candidates_token_count) were
    inspected directly off the installed package's types, not guessed.

    Default model history: this originally defaulted to
    "gemini-2.5-flash", which turned out to be already deprecated for
    new API keys by the time of first live use — Google's API returns
    a 404 whose message names the replacement directly ("This model
    models/gemini-2.5-flash is no longer available to new users...").
    Confirmed against the real API that "gemini-3.6-flash" (the model
    that 404 pointed to) works reliably; the "gemini-flash-latest"
    alias also works but returned transient 503s ("high demand") on
    2 of 3 attempts during verification, so a specific current model
    name was kept as the default rather than the alias — same
    trade-off Claude's own CLAUDE_MODEL default makes elsewhere in this
    file (a specific model, not an auto-tracking alias). Whichever
    default is current, GEMINI_MODEL always overrides it without
    touching this code.
    """

    def __init__(self, model: str | None = None):
        from google import genai

        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY not set")
        self._client = genai.Client(api_key=api_key)
        self.model = model or os.environ.get("GEMINI_MODEL", "gemini-3.6-flash")
        self.name = f"gemini:{self.model}"

    # Statuses worth another try: rate limiting and server-side trouble
    # (Gemini answers "503 UNAVAILABLE ... high demand" in bursts). A 4xx
    # other than 429 is a real problem with the request and is not retried.
    TRANSIENT_STATUS = frozenset({429, 500, 502, 503, 504})
    BACKOFF_SECONDS = 2.0
    # A server-requested wait longer than this is not transient (the free
    # tier's daily quota answers 429 with retryDelay of hours): fail now.
    MAX_SERVER_DELAY_SECONDS = 30.0

    @staticmethod
    def _server_retry_delay(err) -> float | None:
        """Seconds from the error's google.rpc.RetryInfo, if it has one."""
        details = err.details.get("error", {}).get("details", []) if isinstance(err.details, dict) else []
        for item in details if isinstance(details, list) else []:
            delay = item.get("retryDelay") if isinstance(item, dict) else None
            if isinstance(delay, str) and delay.endswith("s"):
                try:
                    return float(delay[:-1])
                except ValueError:
                    return None
        return None

    def complete(self, system: str, prompt: str, max_tokens: int = 1500) -> str:
        from google.genai import errors, types

        attempts = max(1, int(os.environ.get("GEMINI_RETRY_ATTEMPTS", "3")))
        for attempt in range(1, attempts + 1):
            try:
                resp = self._client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system,
                        max_output_tokens=max_tokens,
                    ),
                )
                break
            except errors.APIError as e:
                server_delay = self._server_retry_delay(e)
                if (e.code not in self.TRANSIENT_STATUS or attempt == attempts
                        or (server_delay is not None and server_delay > self.MAX_SERVER_DELAY_SECONDS)):
                    raise  # the caller labels the fallback with this error
                time.sleep(server_delay if server_delay is not None
                           else self.BACKOFF_SECONDS * 2 ** (attempt - 1))
        usage = getattr(resp, "usage_metadata", None)
        self._record_usage(
            getattr(usage, "prompt_token_count", None) or 0,
            getattr(usage, "candidates_token_count", None) or 0,
        )
        return resp.text or ""


class StubLLM(LLM):
    """
    Deterministic, zero-dependency fallback. Used automatically when no
    API key is configured, so `docker compose up` / a fresh clone still
    produces a working (if lower-quality) end-to-end run. Every output
    is tagged so it is never confused with a real model response.
    """

    name = "stub:deterministic"

    def complete(self, system: str, prompt: str, max_tokens: int = 1500) -> str:
        self._record_usage(0, 0)
        return (
            "[STUB LLM — no working LLM credentials configured for the "
            "selected LLM_BACKEND, this is not a real model response]\n\n"
            f"Prompt received ({len(prompt)} chars). Set ANTHROPIC_API_KEY "
            "(default backend), GEMINI_API_KEY (LLM_BACKEND=gemini), or AWS "
            "credentials (LLM_BACKEND=bedrock) to get real LLM-generated "
            "reasoning here."
        )


def describe_configured_llm() -> dict:
    """What get_llm() would select, from configuration alone — no provider
    client is constructed and no network call is made (used by /health,
    #5). `credentials_present` only means the expected key/vars are set;
    whether the provider accepts them is only known after a real call."""
    backend = os.environ.get("LLM_BACKEND", "anthropic")
    if backend == "bedrock":
        model = os.environ.get("BEDROCK_MODEL_ID", "global.anthropic.claude-sonnet-4-6")
        # Bedrock resolves AWS credentials lazily (task role, env, profile);
        # there is no cheap, network-free way to confirm them here.
        return {"llm_backend": backend, "active_llm": f"bedrock:{model}", "credentials_present": None}
    if backend == "gemini":
        has_key = bool(os.environ.get("GEMINI_API_KEY"))
        model = os.environ.get("GEMINI_MODEL", "gemini-3.6-flash")
        return {"llm_backend": backend, "active_llm": f"gemini:{model}" if has_key else StubLLM.name,
                "credentials_present": has_key}
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    model = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5")
    return {"llm_backend": backend, "active_llm": f"claude:{model}" if has_key else StubLLM.name,
            "credentials_present": has_key}


def get_llm() -> LLM:
    """Factory — this is the single call site every node should use."""
    backend = os.environ.get("LLM_BACKEND", "anthropic")
    if backend == "bedrock":
        try:
            return BedrockLLM()
        except Exception:
            pass
    elif backend == "gemini":
        try:
            return GeminiLLM()
        except Exception:
            pass
    elif os.environ.get("ANTHROPIC_API_KEY"):
        try:
            return ClaudeLLM()
        except Exception:
            pass
    return StubLLM()
