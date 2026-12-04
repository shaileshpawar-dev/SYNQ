"""Says which SYNQ settings are set in .env, never what they are.

    .venv312\\Scripts\\python scripts\\key_status.py [path\\to\\.env]

Secret settings print only `set` / `unset`. A few non-secret selectors
(LLM_BACKEND, the store backends) also show their value, because a wrong
value there is the usual reason a local run doesn't do what you expect.
Exit code 0 when every required name is set, 1 otherwise.
"""

from __future__ import annotations

import sys
from pathlib import Path

SECRET_NAMES = ("GEMINI_API_KEY", "SYNQ_API_KEYS", "SYNQ_ADMIN_API_KEY", "ANTHROPIC_API_KEY",
                "POSTGRES_DSN", "GITHUB_TOKEN")
SHOWN_NAMES = ("LLM_BACKEND", "GEMINI_MODEL", "VECTOR_STORE_BACKEND", "JOB_STORE_BACKEND",
               "TRACE_STORE_BACKEND", "MEMORY_STORE_BACKEND")
REQUIRED = ("GEMINI_API_KEY", "SYNQ_API_KEYS", "SYNQ_ADMIN_API_KEY", "LLM_BACKEND")
# Values that are only placeholders, so they count as unset.
PLACEHOLDERS = {"", "changeme", "your-key-here", "<random>", "replace-me"}


def is_set(value: str | None) -> bool:
    return value is not None and value.strip().strip("'\"").lower() not in PLACEHOLDERS \
        and not value.strip().startswith("<")


def key_status(values: dict[str, str | None]) -> list[tuple[str, str]]:
    """(name, status) rows. Never contains a secret value."""
    rows = [(name, "set" if is_set(values.get(name)) else "unset") for name in SECRET_NAMES]
    for name in SHOWN_NAMES:
        value = values.get(name)
        rows.append((name, f"set: {value.strip()}" if is_set(value) else "unset (default)"))
    return rows


def problems(values: dict[str, str | None]) -> list[str]:
    out = [f"{name} is not set" for name in REQUIRED if not is_set(values.get(name))]
    backend = (values.get("LLM_BACKEND") or "").strip().lower()
    if is_set(values.get("LLM_BACKEND")) and backend != "gemini":
        out.append(f"LLM_BACKEND is '{backend}', expected 'gemini' for a real local run")
    admin, users = values.get("SYNQ_ADMIN_API_KEY"), values.get("SYNQ_API_KEYS") or ""
    if is_set(users) and not all(":" in part for part in users.split(",") if part.strip()):
        out.append("SYNQ_API_KEYS must look like name:key[,name2:key2]")
    if is_set(admin) and admin in [p.split(":", 1)[-1] for p in users.split(",")]:
        out.append("SYNQ_ADMIN_API_KEY must differ from every user key")
    return out


def main(argv: list[str]) -> int:
    from dotenv import dotenv_values

    path = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parent.parent / ".env"
    if not path.is_file():
        print(f"{path} not found (copy .env.example to .env first)")
        return 1
    values = dotenv_values(path)
    width = max(len(n) for n in (*SECRET_NAMES, *SHOWN_NAMES))
    for name, status in key_status(values):
        print(f"  {name:<{width}}  {status}")
    found = problems(values)
    for p in found:
        print(f"  ! {p}")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
