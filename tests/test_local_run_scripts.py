"""Local-run prompt: pure logic of scripts/key_status.py and scripts/smoke_local.py.
Neither script may ever print a secret value."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # @dataclass looks its module up here
    spec.loader.exec_module(mod)
    return mod


ks = _load("key_status")
smoke = _load("smoke_local")

SECRET = "s3cr3t-value-that-must-not-print"


# --------------------------------------------------------------------------- key_status

def test_key_status_never_contains_a_secret_value():
    values = {"GEMINI_API_KEY": SECRET, "SYNQ_API_KEYS": f"shailesh:{SECRET}", "SYNQ_ADMIN_API_KEY": SECRET + "2",
              "LLM_BACKEND": "gemini"}
    rows = dict(ks.key_status(values))
    assert rows["GEMINI_API_KEY"] == "set" and rows["SYNQ_API_KEYS"] == "set"
    assert rows["ANTHROPIC_API_KEY"] == "unset"
    assert rows["LLM_BACKEND"] == "set: gemini"  # a selector, not a secret
    assert SECRET not in repr(ks.key_status(values)) + repr(ks.problems(values))


@pytest.mark.parametrize("value, expected", [
    (None, False), ("", False), ("  ", False), ("<random>", False), ("changeme", False), ('""', False),
    ("abc123", True),
])
def test_placeholders_count_as_unset(value, expected):
    assert ks.is_set(value) is expected


def test_problems_explain_what_is_wrong_without_values():
    assert ks.problems({}) == [f"{n} is not set" for n in ks.REQUIRED]
    bad = {"GEMINI_API_KEY": "k", "SYNQ_API_KEYS": "nocolon", "SYNQ_ADMIN_API_KEY": "a", "LLM_BACKEND": "anthropic"}
    found = ks.problems(bad)
    assert any("expected 'gemini'" in p for p in found)
    assert any("name:key" in p for p in found)
    same = {"GEMINI_API_KEY": "k", "SYNQ_API_KEYS": f"u:{SECRET}", "SYNQ_ADMIN_API_KEY": SECRET, "LLM_BACKEND": "gemini"}
    assert ks.problems(same) == ["SYNQ_ADMIN_API_KEY must differ from every user key"]


def test_main_prints_only_status(tmp_path, capsys):
    env = tmp_path / ".env"
    env.write_text(f"GEMINI_API_KEY={SECRET}\nLLM_BACKEND=gemini\nSYNQ_API_KEYS=a:{SECRET}1,b:{SECRET}2\n"
                   f"SYNQ_ADMIN_API_KEY={SECRET}3\n", encoding="utf-8")
    assert ks.main(["key_status.py", str(env)]) == 0
    out = capsys.readouterr().out
    assert SECRET not in out and "GEMINI_API_KEY" in out and "set" in out


# --------------------------------------------------------------------------- smoke_local

def test_parse_sse_drops_heartbeats_and_reads_json():
    body = ("event: stage_started\ndata: {\"stage\": \"plan\"}\n\n"
            ": comment\nevent: heartbeat\ndata: {}\n\n"
            "id: 3\nevent: stage_finished\ndata: {\"stage\": \"plan\", \"duration_ms\": 5}\n\n"
            "event: done\ndata: {\"status\": \"completed\"}\n\n")
    events = smoke.parse_sse(body.replace("\n", "\r\n"))
    assert [n for n, _ in events] == ["stage_started", "stage_finished", "done"]
    assert events[1][1]["duration_ms"] == 5


@pytest.mark.parametrize("model, real", [
    ("gemini:gemini-3.6-flash", True), ("template:deterministic", False), ("stub:deterministic", False),
    ("claude:claude-sonnet-5", False), ("", False), (None, False),
])
def test_only_a_real_gemini_model_counts(model, real):
    assert smoke.is_real_model(model) is real


def test_offtopic_honesty():
    honest = {"evidence": [], "final_report_markdown": "**No relevant evidence found.** None ..."}
    assert smoke.offtopic_is_honest(honest)[0] is True
    silent = {"evidence": [], "final_report_markdown": "Here is a report."}
    assert smoke.offtopic_is_honest(silent)[0] is False
    leaked = {"evidence": [{"source": "curated_paper_corpus"}], "final_report_markdown": "x"}
    assert smoke.offtopic_is_honest(leaked) == (False, "1 built-in agent-memory corpus item(s) in the evidence")
    web = {"evidence": [{"source": "web_search_api"}], "final_report_markdown": "x"}
    assert smoke.offtopic_is_honest(web)[0] is True
    memories = {"evidence": [], "memories_retrieved": [{"concept": "x"}], "final_report_markdown": "No relevant evidence found"}
    assert smoke.offtopic_is_honest(memories)[0] is False


def test_keys_come_from_environment_first_then_dotenv():
    dotenv = {"SYNQ_API_KEYS": "shailesh:u1, second:u2", "SYNQ_ADMIN_API_KEY": "adm"}
    assert smoke.load_keys({}, dotenv) == {"user": "u1", "other": "u2", "admin": "adm"}
    assert smoke.load_keys({"SYNQ_SMOKE_USER_KEY": "e1"}, dotenv)["user"] == "e1"
    assert smoke.load_keys({}, {"SYNQ_API_KEYS": "only:one"}) == {"user": "one", "other": None, "admin": None}
    assert smoke.load_keys({}, {}) == {"user": None, "other": None, "admin": None}


def test_summary_and_markdown_table():
    results = [smoke.Result(2, "auth", "PASS", "a|b"), smoke.Result(1, "health", "FAIL", "x"),
               smoke.Result(9, "rate limit", "SKIP")]
    assert smoke.summarise(results) == {"PASS": 1, "FAIL": 1, "SKIP": 1, "ok": False}
    assert smoke.summarise([smoke.Result(1, "h", "PASS")])["ok"] is True
    assert smoke.summarise([smoke.Result(1, "h", "SKIP")])["ok"] is False  # nothing actually passed
    md = smoke.to_markdown(results, real_runs=3, base_url="http://localhost:8000")
    lines = md.splitlines()
    assert "real research runs used: 3" in lines[0]
    assert lines[4].startswith("| 1 | health | FAIL")  # sorted by number
    assert "a/b" in md  # pipes in details can't break the table
    assert md.rstrip().endswith("1 passed, 1 failed, 1 skipped")
