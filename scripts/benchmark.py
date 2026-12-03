"""SYNQ benchmark: run a fixed question set through the HTTP API.

    SYNQ_BENCHMARK_API_KEY=... python scripts/benchmark.py --base-url http://127.0.0.1:8000

Each question goes through the public API exactly as a user's would: POST
/research, poll GET /research/{id}/status until it finishes, then GET
/research/{id}. Writes reports/benchmark-<date>.json (every run) and
reports/benchmark-<date>.md (the summary).

Metrics (all computed from what the API returns, nothing estimated):

  accuracy       share of questions whose gold answer appears in the
                 report's text (References section excluded), after
                 normalising case, punctuation, articles and spacing.
                 This is a LENIENT STRING-MATCH grader, not SimpleQA's
                 official LLM grader: it can count a hedged report that
                 mentions the answer as correct. Labelled as such.
  citation_rate  share of completed runs whose result has at least one
                 cited evidence item.
  mean_latency_s wall time from POST /research to a terminal status.
  cost_usd       sum and mean of the run's own cumulative LLM cost
                 (eval_scores.cost_usd).
  real_inference share of runs where a real model answered
                 (llm_inference_succeeded). With the stub or the
                 deterministic fallback this is 0, and the numbers say
                 nothing about model quality.

The API key is read from SYNQ_BENCHMARK_API_KEY only (never a command-line
argument, so it can't land in shell history) and is never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import string
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_QUESTIONS = ROOT / "benchmarks" / "simpleqa_50.json"
GRADER = "lenient-string-match (gold answer contained in the report text; not the official SimpleQA LLM grader)"
TERMINAL = {"completed", "failed", "cancelled"}


class HttpClient(Protocol):  # httpx.Client and FastAPI's TestClient both fit
    def post(self, url: str, **kwargs: Any) -> Any: ...
    def get(self, url: str, **kwargs: Any) -> Any: ...


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = text.translate(str.maketrans({c: " " for c in string.punctuation}))
    text = re.sub(r"\b(a|an|the)\b", " ", text)
    return " ".join(text.split())


def report_body(markdown: str) -> str:
    """The report without its References list (source titles there would
    otherwise count as answers)."""
    return re.split(r"^## References\s*$", markdown or "", maxsplit=1, flags=re.M)[0]


def is_correct(gold: str, report_markdown: str) -> bool:
    answer = normalise(gold)
    return bool(answer) and f" {answer} " in f" {normalise(report_body(report_markdown))} "


def run_question(client: HttpClient, question: dict, headers: dict, timeout_s: float,
                 poll_s: float = 0.5) -> dict:
    started = time.perf_counter()
    record: dict[str, Any] = {"id": question["id"], "problem": question["problem"], "answer": question["answer"]}
    resp = client.post("/research", json={"query": question["problem"]}, headers=headers)
    if resp.status_code != 202:
        return {**record, "status": "rejected", "http_status": resp.status_code, "correct": False,
                "cited": False, "latency_s": round(time.perf_counter() - started, 3), "cost_usd": 0.0,
                "real_inference": False}
    run_id = resp.json()["run_id"]
    status = "timeout"
    while time.perf_counter() - started < timeout_s:
        status = client.get(f"/research/{run_id}/status", headers=headers).json()["status"]
        if status in TERMINAL:
            break
        time.sleep(poll_s)
    latency = time.perf_counter() - started
    result = {}
    if status == "completed":
        result = client.get(f"/research/{run_id}", headers=headers).json().get("result") or {}
    report = result.get("final_report_markdown") or ""
    eval_scores = result.get("eval_scores") or {}
    return {**record, "run_id": run_id, "status": status,
            "correct": status == "completed" and is_correct(question["answer"], report),
            "cited": bool(result.get("evidence")),
            "latency_s": round(latency, 3),
            "cost_usd": float(eval_scores.get("cost_usd") or 0.0),
            "real_inference": bool(result.get("llm_inference_succeeded")),
            "model": result.get("reasoning_model_used") or ""}


def summarise(runs: list[dict]) -> dict:
    n = len(runs)
    completed = [r for r in runs if r["status"] == "completed"]
    costs = [r["cost_usd"] for r in runs]
    return {
        "questions": n,
        "completed": len(completed),
        "accuracy": round(sum(r["correct"] for r in runs) / n, 4) if n else None,
        "citation_rate": round(sum(r["cited"] for r in completed) / len(completed), 4) if completed else None,
        "mean_latency_s": round(statistics.mean(r["latency_s"] for r in runs), 3) if n else None,
        "total_cost_usd": round(sum(costs), 6),
        "mean_cost_usd": round(statistics.mean(costs), 6) if n else None,
        "real_inference_rate": round(sum(r["real_inference"] for r in runs) / n, 4) if n else None,
        "models": sorted({r.get("model") for r in runs if r.get("model")}),
    }


def to_markdown(report: dict) -> str:
    s = report["summary"]
    pct = lambda x: "n/a" if x is None else f"{x * 100:.1f}%"  # noqa: E731
    lines = [
        f"# SYNQ benchmark: {report['dataset']['name']}",
        "",
        f"- Run at: {report['started_at']} against `{report['base_url']}`",
        f"- Dataset: {report['dataset']['source']} ({report['dataset']['licence']}); "
        f"selection: {report['dataset']['selection']}",
        f"- Grader: {report['grader']}",
        f"- Real model inference: {pct(s['real_inference_rate'])} of runs"
        + (" — **no real model answered; these numbers say nothing about model quality**"
           if not s["real_inference_rate"] else ""),
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Questions | {s['questions']} ({s['completed']} completed) |",
        f"| Accuracy (lenient string match) | {pct(s['accuracy'])} |",
        f"| Citation rate | {pct(s['citation_rate'])} |",
        f"| Mean latency | {s['mean_latency_s']} s |",
        f"| Cost | ${s['total_cost_usd']:.4f} total, ${(s['mean_cost_usd'] or 0):.4f} per question |",
        f"| Models | {', '.join(s['models']) or 'n/a'} |",
        "",
        "| # | Question | Gold answer | Status | Correct | Cited | Latency (s) |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    cell = lambda t: str(t).replace("|", "\\|").replace("\n", " ")  # noqa: E731
    for r in report["runs"]:
        lines.append(f"| {r['id']} | {cell(r['problem'])} | {cell(r['answer'])} | {r['status']} | "
                     f"{'yes' if r['correct'] else 'no'} | {'yes' if r['cited'] else 'no'} | {r['latency_s']} |")
    return "\n".join(lines) + "\n"


def run_benchmark(client: HttpClient, *, base_url: str, api_key: str, questions_path: Path = DEFAULT_QUESTIONS,
                  limit: int | None = None, out_dir: Path = ROOT / "reports", timeout_s: float = 600.0,
                  poll_s: float = 0.5, today: str | None = None) -> tuple[Path, Path, dict]:
    dataset = json.loads(questions_path.read_text(encoding="utf-8"))
    questions = dataset["questions"][:limit] if limit else dataset["questions"]
    headers = {"X-API-Key": api_key}
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    runs = []
    for i, q in enumerate(questions, 1):
        runs.append(run_question(client, q, headers, timeout_s, poll_s))
        print(f"[{i}/{len(questions)}] {q['id']}: {runs[-1]['status']}", file=sys.stderr)
    report = {
        "started_at": started_at, "base_url": base_url, "grader": GRADER,
        "dataset": {k: dataset[k] for k in ("name", "source", "licence", "selection", "source_sha256")},
        "summary": summarise(runs), "runs": runs,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"benchmark-{today or datetime.now(timezone.utc).date().isoformat()}"
    json_path, md_path = out_dir / f"{stem}.json", out_dir / f"{stem}.md"
    json_path.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    md_path.write_text(to_markdown(report), encoding="utf-8")
    return json_path, md_path, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-url", required=True, help="e.g. http://127.0.0.1:8000")
    parser.add_argument("--questions", type=Path, default=DEFAULT_QUESTIONS)
    parser.add_argument("--limit", type=int, default=None, help="only the first N questions")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "reports")
    parser.add_argument("--timeout", type=float, default=600.0, help="seconds per question")
    args = parser.parse_args(argv)
    api_key = os.environ.get("SYNQ_BENCHMARK_API_KEY", "")
    if not api_key:
        parser.error("set SYNQ_BENCHMARK_API_KEY (a SYNQ API key allowed to start research)")
    import httpx

    with httpx.Client(base_url=args.base_url, timeout=60.0) as client:
        json_path, md_path, report = run_benchmark(
            client, base_url=args.base_url, api_key=api_key, questions_path=args.questions,
            limit=args.limit, out_dir=args.out_dir, timeout_s=args.timeout)
    print(json.dumps(report["summary"], indent=1))
    print(f"wrote {json_path} and {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
