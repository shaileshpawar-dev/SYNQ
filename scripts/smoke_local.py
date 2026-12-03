"""End-to-end smoke test of a RUNNING SYNQ server (local, Docker or remote).

    .venv312\\Scripts\\python scripts\\smoke_local.py --base-url http://localhost:8000

Calls the real HTTP API with real keys and prints PASS / FAIL / SKIP per
check. Keys come from the environment (SYNQ_SMOKE_USER_KEY,
SYNQ_SMOKE_OTHER_KEY, SYNQ_SMOKE_ADMIN_KEY) or, if those are unset, from
.env (the first two users in SYNQ_API_KEYS, and SYNQ_ADMIN_API_KEY). Keys
are never printed.

Real model use is small on purpose: three research runs (an agent-memory
question, an off-topic question, and one plan-mode run over two uploaded
documents). Everything else reuses those runs. The rate-limit check runs
against a separate throwaway server on the stub model, started by this
script (tests/browser_server.py), so it costs no model calls.

Checks:
  1 health   /health is ok and the backend is gemini with a key
  2 auth     no key -> 401, wrong key -> 403, another user can't read a run
  3 research a real run completes with a real Gemini model, evidence and a report
  4 offtopic an off-topic question gets an honest "no relevant evidence" report
  5 sse      /research/{id}/events streams stages through to `done`
  6 export   md / docx / pdf export, each opened and its title checked
  7 docs     .md + .pdf upload; a run cites a user_document; another user can't see them
  8 plan     plan mode: plan -> questions -> approve -> completed
  9 ratelimit the 6th quick POST gets 429 (throwaway stub server)
 10 stats    /stats real-inference rate > 0
"""

from __future__ import annotations

import argparse
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILTIN_CORPUS_SOURCES = {"curated_paper_corpus", "internal_doc", "paper_summary", "benchmark", "graph_traversal"}
MEMORY_QUESTION = "How should an AI agent manage long-term memory: vector stores, knowledge graphs or summaries?"
OFFTOPIC_QUESTION = "How do I bake sourdough?"
DOC_QUESTION = "What does the SYNQ smoke-test note say about the Kestrel memory compaction schedule?"
DOC_MD = """# SYNQ smoke-test note

The Kestrel memory compaction schedule runs every 90 minutes. Kestrel compaction
merges episodic memories older than seven days into weekly summaries, and the
Kestrel memory compaction schedule keeps the newest 500 episodic memories untouched.
"""
DOC_PDF_TEXT = ("Kestrel memory compaction appendix: the Kestrel compaction schedule pauses during "
                "backups, and Kestrel summaries are stored in the knowledge graph.")
TERMINAL = {"completed", "failed", "cancelled"}


# --------------------------------------------------------------------------- results

@dataclass
class Result:
    number: int
    name: str
    status: str  # PASS / FAIL / SKIP
    detail: str = ""


@dataclass
class Report:
    results: list[Result] = field(default_factory=list)
    real_runs: int = 0

    def add(self, number: int, name: str, ok: bool | None, detail: str = "") -> None:
        status = "SKIP" if ok is None else ("PASS" if ok else "FAIL")
        self.results.append(Result(number, name, status, detail))
        print(f"[{status}] {number:>2} {name}: {detail}", flush=True)


def summarise(results: list[Result]) -> dict:
    counts = {s: sum(r.status == s for r in results) for s in ("PASS", "FAIL", "SKIP")}
    return {**counts, "ok": counts["FAIL"] == 0 and counts["PASS"] > 0}


def to_markdown(results: list[Result], real_runs: int, base_url: str) -> str:
    lines = [f"Smoke test against `{base_url}`: real research runs used: {real_runs}", "",
             "| # | Check | Result | Detail |", "| --- | --- | --- | --- |"]
    for r in sorted(results, key=lambda r: r.number):
        lines.append(f"| {r.number} | {r.name} | {r.status} | {r.detail.replace('|', '/')} |")
    s = summarise(results)
    lines += ["", f"{s['PASS']} passed, {s['FAIL']} failed, {s['SKIP']} skipped"]
    return "\n".join(lines) + "\n"


def parse_sse(text: str) -> list[tuple[str, dict]]:
    """(event, data) pairs from a text/event-stream body; heartbeats dropped."""
    events = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        name, data = "message", {}
        for line in block.split("\n"):
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                try:
                    data = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    data = {}
        if block.strip() and name != "heartbeat":
            events.append((name, data))
    return events


def is_real_model(model_used: str | None) -> bool:
    m = (model_used or "").lower()
    return m.startswith("gemini:") and "stub" not in m and "template" not in m


def offtopic_is_honest(result: dict) -> tuple[bool, str]:
    evidence = result.get("evidence") or []
    corpus = [e for e in evidence if e.get("source") in BUILTIN_CORPUS_SOURCES]
    if corpus:
        return False, f"{len(corpus)} built-in agent-memory corpus item(s) in the evidence"
    if result.get("memories_retrieved"):
        return False, "agent-memory memories were retrieved"
    if not evidence:
        ok = "No relevant evidence found" in (result.get("final_report_markdown") or "")
        return ok, "no evidence; report says 'No relevant evidence found'" if ok else "no evidence but no honest notice"
    return True, f"{len(evidence)} item(s), none from the built-in corpus"


def load_keys(env: dict[str, str | None], dotenv: dict[str, str | None]) -> dict[str, str | None]:
    """user / other / admin keys. Environment first, then .env."""
    users = [p.split(":", 1)[1].strip() for p in (dotenv.get("SYNQ_API_KEYS") or "").split(",")
             if ":" in p and p.split(":", 1)[1].strip()]
    return {
        "user": env.get("SYNQ_SMOKE_USER_KEY") or (users[0] if users else None),
        "other": env.get("SYNQ_SMOKE_OTHER_KEY") or (users[1] if len(users) > 1 else None),
        "admin": env.get("SYNQ_SMOKE_ADMIN_KEY") or dotenv.get("SYNQ_ADMIN_API_KEY") or None,
    }


# --------------------------------------------------------------------------- helpers

def _pdf_bytes(text: str) -> bytes:
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=11)
    pdf.multi_cell(0, 6, text)
    return bytes(pdf.output())


class Smoke:
    def __init__(self, base_url: str, keys: dict, max_real_runs: int, run_timeout: float):
        import httpx

        self.http = httpx.Client(base_url=base_url, timeout=60.0)
        self.base_url = base_url
        self.keys = keys
        self.max_real_runs = max_real_runs
        self.run_timeout = run_timeout
        self.report = Report()
        self.memory_run: dict | None = None
        self.sse_events: list[tuple[str, dict]] = []

    def h(self, who: str) -> dict:
        return {"X-API-Key": self.keys[who]} if self.keys.get(who) else {}

    def start_run(self, who: str, payload: dict) -> dict:
        if self.report.real_runs >= self.max_real_runs:
            raise RuntimeError(f"real-run budget ({self.max_real_runs}) used up")
        for _ in range(20):
            resp = self.http.post("/research", json=payload, headers=self.h(who))
            if resp.status_code != 429:
                break
            wait = float(resp.headers.get("Retry-After", "30"))
            print(f"     rate limited, waiting {wait:.0f}s", flush=True)
            time.sleep(min(wait, 600))
        resp.raise_for_status()
        if payload.get("mode") != "plan":
            self.report.real_runs += 1
        return resp.json()

    def wait(self, who: str, run_id: str) -> dict:
        deadline = time.time() + self.run_timeout
        while time.time() < deadline:
            st = self.http.get(f"/research/{run_id}/status", headers=self.h(who))
            if st.status_code == 200 and st.json()["status"] in TERMINAL:
                break
            time.sleep(2)
        return self.http.get(f"/research/{run_id}", headers=self.h(who)).json()

    def stream(self, who: str, run_id: str) -> list[tuple[str, dict]]:
        with self.http.stream("GET", f"/research/{run_id}/events", headers=self.h(who),
                              timeout=self.run_timeout) as resp:
            resp.raise_for_status()
            body = "".join(resp.iter_text())
        return parse_sse(body)

    # ------------------------------------------------------------------ checks

    def check_health(self) -> None:
        body = self.http.get("/health").json()
        ok = body.get("status") == "ok" and body.get("llm_backend") == "gemini" and body.get("credentials_present") is True
        self.report.add(1, "health", ok, f"backend={body.get('llm_backend')} active={body.get('active_llm')} "
                                         f"key_present={body.get('credentials_present')}")

    def check_research_sse_export(self) -> None:
        job = self.start_run("user", {"query": MEMORY_QUESTION})
        run_id = job["run_id"]
        try:
            self.sse_events = self.stream("user", run_id)
        except Exception as e:  # noqa: BLE001 — reported as the check's failure
            self.sse_events = []
            sse_error = f"{type(e).__name__}"
        else:
            sse_error = ""
        job = self.wait("user", run_id)
        self.memory_run = job
        r = job.get("result") or {}
        q = r.get("quality_gate") or {}
        model = r.get("reasoning_model_used")
        ok = (job["status"] == "completed" and is_real_model(model) and bool(q.get("llm_inference_succeeded"))
              and bool(r.get("evidence")) and bool((r.get("final_report_markdown") or "").strip())
              and q.get("verification_method") in ("llm_entailment", "heuristic_keyword"))
        self.report.add(3, "research (real model)", ok,
                        f"status={job['status']} model={model} evidence={len(r.get('evidence') or [])} "
                        f"verification_method={q.get('verification_method')} "
                        f"llm_inference_succeeded={q.get('llm_inference_succeeded')} "
                        f"provider_error={q.get('provider_error')}")

        names = [n for n, _ in self.sse_events]
        stages = sorted({d.get("stage") for n, d in self.sse_events if n == "stage_finished" and d.get("stage")})
        ok = bool(names) and names[-1] == "done" and len(stages) >= 3
        self.report.add(5, "sse", ok, sse_error or f"{len(names)} events, {len(stages)} stages finished, last={names[-1] if names else None}")

        self.check_export(run_id)

    def check_export(self, run_id: str) -> None:
        from docx import Document
        from pypdf import PdfReader

        title = f"Research Report: {MEMORY_QUESTION}"
        found = {}
        for fmt in ("md", "docx", "pdf"):
            resp = self.http.get(f"/research/{run_id}/export", params={"format": fmt}, headers=self.h("user"))
            if resp.status_code != 200:
                found[fmt] = f"HTTP {resp.status_code}"
                continue
            if fmt == "md":
                got = resp.text.lstrip().splitlines()[0].lstrip("# ").strip()
            elif fmt == "docx":
                got = Document(io.BytesIO(resp.content)).core_properties.title or ""
            else:
                got = (PdfReader(io.BytesIO(resp.content)).metadata or {}).get("/Title", "")
            found[fmt] = "ok" if got.strip() == title else f"title={got[:60]!r}"
        self.report.add(6, "export md/docx/pdf", all(v == "ok" for v in found.values()),
                        ", ".join(f"{k}:{v}" for k, v in found.items()))

    def check_auth(self) -> None:
        details, ok = [], True
        no_key = self.http.get("/runs").status_code
        wrong = self.http.get("/runs", headers={"X-API-Key": "definitely-not-a-key"}).status_code
        ok &= no_key == 401 and wrong == 403
        details.append(f"no key={no_key}, wrong key={wrong}")
        if self.memory_run and self.keys.get("other"):
            other = self.http.get(f"/research/{self.memory_run['run_id']}", headers=self.h("other")).status_code
            listed = [r["run_id"] for r in self.http.get("/runs", headers=self.h("other")).json()]
            ok &= other == 404 and self.memory_run["run_id"] not in listed
            details.append(f"other user reading user's run={other}, in other's /runs={self.memory_run['run_id'] in listed}")
        elif not self.keys.get("other"):
            ok = False
            details.append("no second user key in SYNQ_API_KEYS, scoping not checked")
        self.report.add(2, "auth", ok, "; ".join(details))

    def check_offtopic(self) -> None:
        job = self.wait("user", self.start_run("user", {"query": OFFTOPIC_QUESTION})["run_id"])
        r = job.get("result") or {}
        ok, why = offtopic_is_honest(r) if job["status"] == "completed" else (False, f"status={job['status']}")
        self.report.add(4, "off-topic", ok, f"{why}; model={r.get('reasoning_model_used')}")

    def check_docs_and_plan(self) -> None:
        up_md = self.http.post("/documents", headers=self.h("user"),
                               files={"file": ("smoke-kestrel.md", DOC_MD.encode(), "text/markdown")})
        up_pdf = self.http.post("/documents", headers=self.h("user"),
                                files={"file": ("smoke-kestrel.pdf", _pdf_bytes(DOC_PDF_TEXT), "application/pdf")})
        uploaded = up_md.status_code == 201 and up_pdf.status_code == 201
        ids = [u.json()["doc_id"] for u in (up_md, up_pdf) if u.status_code == 201]
        mine = {d["doc_id"] for d in self.http.get("/documents", headers=self.h("user")).json()}
        theirs = ({d["doc_id"] for d in self.http.get("/documents", headers=self.h("other")).json()}
                  if self.keys.get("other") else None)
        cant_delete = (self.http.delete(f"/documents/{ids[0]}", headers=self.h("other")).status_code == 404
                       if ids and self.keys.get("other") else None)

        plan = self.start_run("user", {"query": DOC_QUESTION, "mode": "plan"})
        review = (plan.get("result") or {}).get("plan_review") or {}
        questions = review.get("clarifying_questions") or []
        answers = {q["id"]: "Use only my uploaded notes." for q in questions[:2]}
        approve = self.http.post(f"/research/{plan['run_id']}/approve", headers=self.h("user"),
                                 json={"answers": answers})
        if approve.status_code == 202:
            self.report.real_runs += 1
        job = self.wait("user", plan["run_id"]) if approve.status_code == 202 else {"status": f"approve HTTP {approve.status_code}"}
        r = job.get("result") or {}
        ok = (plan.get("status") == "awaiting_approval" and bool(review.get("plan"))
              and approve.status_code == 202 and job.get("status") == "completed")
        self.report.add(8, "plan mode", ok,
                        f"plan status={plan.get('status')}, {len(questions)} question(s) ({review.get('question_source')}), "
                        f"approve={approve.status_code}, run={job.get('status')}, model={r.get('reasoning_model_used')}")

        cited = [e for e in (r.get("evidence") or []) if e.get("source") == "user_document"]
        ok = (uploaded and set(ids) <= mine and theirs is not None and not (set(ids) & theirs)
              and cant_delete is True and bool(cited))
        self.report.add(7, "documents", ok,
                        f"uploaded md={up_md.status_code} pdf={up_pdf.status_code}; listed for owner={set(ids) <= mine}; "
                        f"visible to other user={bool(theirs and set(ids) & theirs)}; other user delete blocked={cant_delete}; "
                        f"user_document evidence={len(cited)}")
        for doc_id in ids:  # leave no smoke documents behind
            self.http.delete(f"/documents/{doc_id}", headers=self.h("user"))

    def check_stats(self) -> None:
        body = self.http.get("/stats", headers=self.h("user")).json()
        rate = body.get("real_llm_inference_rate")
        self.report.add(10, "stats", rate is not None and rate > 0, f"real_llm_inference_rate={rate}")

    def check_rate_limit(self) -> None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        workdir = tempfile.mkdtemp(prefix="synq-ratelimit-")
        env = {**os.environ, "PYTHONPATH": str(ROOT)}
        proc = subprocess.Popen([sys.executable, str(ROOT / "tests" / "browser_server.py"), str(port),
                                 "--rate-limit", "5/600"], cwd=workdir, env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            import httpx

            base = f"http://127.0.0.1:{port}"
            for _ in range(80):
                try:
                    if httpx.get(base + "/health", timeout=1).status_code == 200:
                        break
                except httpx.HTTPError:
                    time.sleep(0.25)
            # tests/conftest.py's throwaway admin key: only valid on this stub server.
            codes = [httpx.post(base + "/research", json={"query": f"rate limit probe {i}", "mode": "plan"},
                                headers={"X-API-Key": "test-admin-key"}, timeout=30).status_code for i in range(6)]
            self.report.add(9, "rate limit (stub server, 5/600)", codes[:5] == [202] * 5 and codes[5] == 429,
                            f"status codes {codes}")
        finally:
            proc.terminate()
            proc.wait(timeout=10)

    def run(self, only: set[int]) -> Report:
        steps = [
            (1, self.check_health), (3, self.check_research_sse_export), (2, self.check_auth),
            (4, self.check_offtopic), (7, self.check_docs_and_plan), (10, self.check_stats),
            (9, self.check_rate_limit),
        ]
        covers = {3: {3, 5, 6}, 7: {7, 8}}
        names = {1: "health", 2: "auth", 3: "research", 4: "off-topic", 5: "sse", 6: "export",
                 7: "documents", 8: "plan mode", 9: "rate limit", 10: "stats"}
        for number, fn in steps:
            numbers = covers.get(number, {number})
            if not numbers & only:
                continue
            try:
                fn()
            except Exception as e:  # noqa: BLE001 — one broken check must not hide the others
                for n in sorted(numbers):
                    if not any(r.number == n for r in self.report.results):
                        self.report.add(n, names[n], False, f"error: {type(e).__name__}: {str(e)[:160]}")
        return self.report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SYNQ end-to-end smoke test against a running server")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--only", default="1,2,3,4,5,6,7,8,9,10", help="comma-separated check numbers")
    parser.add_argument("--max-real-runs", type=int, default=3)
    parser.add_argument("--run-timeout", type=float, default=600.0, help="seconds per research run")
    parser.add_argument("--markdown", type=Path, default=None, help="also write the result table here")
    args = parser.parse_args(argv)

    from dotenv import dotenv_values

    env_file = ROOT / ".env"
    keys = load_keys(dict(os.environ), dotenv_values(env_file) if env_file.is_file() else {})
    print("keys: " + ", ".join(f"{k}={'set' if v else 'unset'}" for k, v in keys.items()))
    if not keys["user"]:
        print("No user key: set SYNQ_API_KEYS in .env (or SYNQ_SMOKE_USER_KEY).")
        return 2

    only = {int(x) for x in args.only.split(",") if x.strip()}
    smoke = Smoke(args.base_url, keys, args.max_real_runs, args.run_timeout)
    report = smoke.run(only)
    table = to_markdown(report.results, report.real_runs, args.base_url)
    print("\n" + table)
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(table, encoding="utf-8")
    return 0 if summarise(report.results)["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
