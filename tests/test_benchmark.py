"""Phase 4 A6: scripts/benchmark.py. Stub model only (the hermetic suite):
it is never run against a real model here."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("synq_benchmark", ROOT / "scripts" / "benchmark.py")
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)


def test_dataset_is_a_fixed_public_subset_with_source_and_licence():
    data = json.loads((ROOT / "benchmarks" / "simpleqa_50.json").read_text(encoding="utf-8"))
    assert len(data["questions"]) == 50
    assert data["source"].startswith("https://openaipublic.blob.core.windows.net/simple-evals/")
    assert "MIT" in data["licence"]
    assert "MIT License" in (ROOT / "benchmarks" / "LICENSE-simpleqa.txt").read_text(encoding="utf-8")
    rows = [q["row"] for q in data["questions"]]
    step = data["source_rows"] // 50
    assert rows == [i * step for i in range(50)]  # the documented selection rule, not hand-picked
    assert len({q["id"] for q in data["questions"]}) == 50
    assert all(q["problem"].strip() and q["answer"].strip() for q in data["questions"])
    assert len(data["source_sha256"]) == 64


@pytest.mark.parametrize("gold, report, expected", [
    ("Michio Sugeno", "The 2010 award went to **Michio Sugeno**.", True),
    ("Michio Sugeno", "The award went to Michio Sugenoff.", False),            # whole words only
    ("The Beatles", "It was beatles, in 1963.", True),                          # articles, case
    ("São Paulo", "Born in Sao Paulo.", True),                                  # accents
    ("1963", "Answer: unknown.\n## References\n- [web] 1963 almanac", False),  # references excluded
    ("", "anything", False),
])
def test_lenient_grader(gold, report, expected):
    assert bench.is_correct(gold, report) is expected


def test_runs_the_questions_through_the_http_api_and_writes_both_reports(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from app.api.main import app
    from tests.conftest import TEST_ADMIN_KEY

    questions = tmp_path / "q.json"
    source = json.loads((ROOT / "benchmarks" / "simpleqa_50.json").read_text(encoding="utf-8"))
    source["questions"] = source["questions"][:2] + [
        {"id": "known", "row": -1, "problem": "Compare vector databases and knowledge graphs", "answer": "vector"}]
    questions.write_text(json.dumps(source), encoding="utf-8")

    client = TestClient(app)
    json_path, md_path, report = bench.run_benchmark(
        client, base_url="testclient", api_key=TEST_ADMIN_KEY, questions_path=questions,
        out_dir=tmp_path / "reports", timeout_s=30, poll_s=0.05, today="2026-12-03")

    assert json_path.name == "benchmark-2026-12-03.json" and md_path.name == "benchmark-2026-12-03.md"
    saved = json.loads(json_path.read_text(encoding="utf-8"))
    assert saved == json.loads(json.dumps(report))
    s = report["summary"]
    assert s["questions"] == 3 and s["completed"] == 3
    assert s["real_inference_rate"] == 0.0  # hermetic stub: no real model answered
    assert s["total_cost_usd"] == 0.0
    assert 0.0 <= s["accuracy"] <= 1.0 and 0.0 <= s["citation_rate"] <= 1.0
    assert s["mean_latency_s"] > 0
    assert next(r for r in report["runs"] if r["id"] == "known")["correct"] is True
    md = md_path.read_text(encoding="utf-8")
    assert "no real model answered" in md and "lenient string match" in md.lower()
    assert TEST_ADMIN_KEY not in md and TEST_ADMIN_KEY not in json_path.read_text(encoding="utf-8")


def test_a_rejected_request_is_recorded_not_crashed(tmp_path):
    from app.api.main import app

    run = bench.run_question(TestClient(app), {"id": "x", "problem": "q?", "answer": "a"},
                             {"X-API-Key": "wrong-key"}, timeout_s=5)
    assert run["status"] == "rejected" and run["http_status"] in (401, 403) and run["correct"] is False


def test_api_key_comes_only_from_the_environment(monkeypatch, capsys):
    monkeypatch.delenv("SYNQ_BENCHMARK_API_KEY", raising=False)
    with pytest.raises(SystemExit):
        bench.main(["--base-url", "http://127.0.0.1:9"])
    assert "SYNQ_BENCHMARK_API_KEY" in capsys.readouterr().err
    src = (ROOT / "scripts" / "benchmark.py").read_text(encoding="utf-8")
    assert "--api-key" not in src


def test_dataset_file_checksum_is_stable():
    """Guards against the fixed set being edited by accident."""
    raw = (ROOT / "benchmarks" / "simpleqa_50.json").read_bytes().replace(b"\r\n", b"\n")  # git autocrlf
    digest = hashlib.sha256(raw).hexdigest()
    assert digest == EXPECTED_DATASET_SHA256


EXPECTED_DATASET_SHA256 = "e20241b34def342c506473afd8586d9fc2d8d5cb59faa8982199bbc8d8358d0c"


class _Resp:
    def __init__(self, status_code, body=None, headers=None):
        self.status_code, self._body, self.headers = status_code, body or {}, headers or {}

    def json(self):
        return self._body


class _FakeClient:
    """Scripted responses: posts and gets are popped in order."""

    def __init__(self, posts, gets):
        self.posts, self.gets = list(posts), list(gets)

    def post(self, url, **kwargs):
        return self.posts.pop(0)

    def get(self, url, **kwargs):
        return self.gets.pop(0)


REPORT = "Answer: Michio Sugeno.\n\n## References\n\n- [web] IEEE awards page\n"
# The real API nests these under result["quality_gate"] (app/api/main.py
# _build_result). An earlier version of this fake put them at the top level,
# which hid a bug: the script then read real_inference as always False.
DONE = _Resp(200, {"result": {"final_report_markdown": REPORT, "reasoning_model_used": "gemini:gemini-3.6-flash",
                              "quality_gate": {"llm_inference_succeeded": True, "citation_accuracy": 0.5},
                              "eval_scores": {"cost_usd": 0.0012}}})
Q = {"id": "q", "problem": "Who received the IEEE Frank Rosenblatt Award in 2010?", "answer": "Michio Sugeno"}


def test_a_429_waits_for_retry_after_instead_of_counting_as_wrong():
    waits = []
    client = _FakeClient(
        posts=[_Resp(429, headers={"Retry-After": "30"}), _Resp(202, {"run_id": "r1"})],
        gets=[_Resp(200, {"status": "completed"}), DONE])
    run = bench.run_question(client, Q, {}, timeout_s=5, sleep=waits.append)
    assert waits[0] == 30.0
    assert run["status"] == "completed" and run["correct"] is True and run["cited"] is True
    assert run["citation_accuracy"] == 0.5
    assert run["real_inference"] is True and run["cost_usd"] == 0.0012


def test_real_inference_and_citation_accuracy_come_from_the_quality_gate():
    """Local-run finding: the benchmark read these from the top level of the
    result, where the API never puts them, so a real Gemini run would have
    been reported as 0% real inference."""
    import inspect

    import app.api.main as api

    src = inspect.getsource(api._build_result)
    assert '"quality_gate": quality_gate' in src
    assert '"llm_inference_succeeded": llm_inference_succeeded' in src
    assert '"citation_accuracy": citation_accuracy' in src
    client = _FakeClient(posts=[_Resp(202, {"run_id": "r1"})], gets=[_Resp(200, {"status": "completed"}), DONE])
    run = bench.run_question(client, Q, {}, timeout_s=5, sleep=lambda s: None)
    assert run["real_inference"] is True


def test_a_failing_status_poll_is_recorded_not_a_crash():
    client = _FakeClient(posts=[_Resp(202, {"run_id": "r1"})],
                         gets=[_Resp(503)] * bench.MAX_POLL_ERRORS)
    run = bench.run_question(client, Q, {}, timeout_s=5, sleep=lambda s: None)
    assert run["status"] == "poll_error_503" and run["correct"] is False


def test_accuracy_is_reported_over_all_and_over_completed_runs():
    runs = [{"status": "completed", "correct": True, "cited": True, "citation_accuracy": 1.0,
             "latency_s": 1.0, "cost_usd": 0.0, "real_inference": False},
            {"status": "rejected", "correct": False, "cited": False, "citation_accuracy": None,
             "latency_s": 0.1, "cost_usd": 0.0, "real_inference": False}]
    s = bench.summarise(runs)
    assert s["accuracy"] == 0.5 and s["accuracy_of_completed"] == 1.0
    assert s["citation_rate"] == 1.0 and s["mean_citation_accuracy"] == 1.0


@pytest.mark.parametrize("report, expected", [
    (REPORT, True),
    ("Answer.\n\n## References\n\n", False),
    ("Answer with evidence but no references section", False),
])
def test_citation_rate_counts_reports_that_list_a_source(report, expected):
    assert bench.lists_a_source(report) is expected
