"""
API security — SYNQ Phase 1 (review items #1, #2).

  - API-key auth, sent as the `X-API-Key` header.
      SYNQ_API_KEYS       comma-separated NAMED user keys, "alice:key1,bob:key2"
                          (#15): the name is the caller's user_id; callers see
                          only their own runs. Unnamed entries map to "anonymous".
      SYNQ_ADMIN_API_KEY  the admin key (may create and delete runs)
    Keys are compared with hmac.compare_digest. Key values are never logged.
    Fail closed: when no key is configured, write routes return 503
    "auth not configured" — unless SYNQ_AUTH_DISABLED=1, which is for
    local development only and logs a warning.
    Missing key -> 401. Wrong key, or a non-admin key on an admin route -> 403.
  - A per-IP sliding-window rate limit on run creation (SYNQ_RATE_LIMIT,
    "<count>/<seconds>", default "5/600"), returning 429 with Retry-After.
    The client IP is the rightmost X-Forwarded-For entry (the one the ALB
    appends); left-hand entries are client-controlled and ignored.
  - A cap on concurrent jobs (MAX_CONCURRENT_JOBS, default 3), counted from
    the job store's queued + running rows; over the cap -> 429.

All settings are read per request, so a change to the environment takes
effect without a restart (and tests can set them with monkeypatch).
"""

from __future__ import annotations

import hmac
import logging
import math
import os
import threading
import time
from collections import deque

from fastapi import Header, HTTPException, Request

logger = logging.getLogger(__name__)

API_KEY_HEADER = "X-API-Key"
DEFAULT_RATE_LIMIT = (5, 600.0)
DEFAULT_MAX_CONCURRENT_JOBS = 3

_disabled_warning_logged = False


ADMIN_NAME = "admin"
UNNAMED_KEY_USER = "anonymous"


class Caller:
    """Who is calling (#15): the key's name is the caller's user_id."""

    def __init__(self, user_id: str, is_admin: bool):
        self.user_id = user_id
        self.is_admin = is_admin

    def can_see(self, owner_user_id: str) -> bool:
        return self.is_admin or owner_user_id == self.user_id


def named_user_keys() -> list[tuple[str, str]]:
    """SYNQ_API_KEYS="alice:key1,bob:key2" -> [("alice", "key1"), ...].
    An entry without a name (the Phase 1 format) is accepted and maps to
    user_id "anonymous", the API's previous default."""
    out = []
    for entry in (os.environ.get("SYNQ_API_KEYS") or "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        name, sep, key = entry.partition(":")
        name, key = (name.strip(), key.strip()) if sep else (UNNAMED_KEY_USER, name.strip())
        name = name or UNNAMED_KEY_USER
        if name == ADMIN_NAME:
            # "admin" is the admin key's identity; a user key with that name
            # would read every run the admin created. Never accept it.
            logger.warning("ignoring a SYNQ_API_KEYS entry named %r: the name is reserved", ADMIN_NAME)
            continue
        if key:
            out.append((name, key))
    return out


def user_keys() -> list[str]:
    return [key for _, key in named_user_keys()]


def admin_key() -> str | None:
    key = (os.environ.get("SYNQ_ADMIN_API_KEY") or "").strip()
    return key or None


def auth_disabled() -> bool:
    global _disabled_warning_logged
    disabled = os.environ.get("SYNQ_AUTH_DISABLED") == "1"
    if disabled and not _disabled_warning_logged:
        logger.warning("SYNQ_AUTH_DISABLED=1: API-key auth is OFF. Use this for local development only.")
        _disabled_warning_logged = True
    return disabled


def _matches_any(candidate: str, keys: list[str]) -> bool:
    # Compare against every key (no early exit) so timing doesn't reveal
    # which, if any, key matched.
    found = False
    for key in keys:
        if hmac.compare_digest(candidate.encode("utf-8"), key.encode("utf-8")):
            found = True
    return found


def _unauthorized() -> HTTPException:
    return HTTPException(status_code=401, detail=f"missing API key: send it in the {API_KEY_HEADER} header",
                         headers={"WWW-Authenticate": "ApiKey"})


def _not_configured() -> HTTPException:
    return HTTPException(status_code=503, detail="auth not configured: set SYNQ_API_KEYS / SYNQ_ADMIN_API_KEY")


def require_api_key(x_api_key: str | None = Header(default=None, alias=API_KEY_HEADER)) -> Caller:
    """Any valid user or admin key. Returns the Caller (#15)."""
    if auth_disabled():
        return Caller(UNNAMED_KEY_USER, is_admin=True)  # local dev: everything visible
    users, admin = named_user_keys(), admin_key()
    if not users and not admin:
        raise _not_configured()
    if not x_api_key:
        raise _unauthorized()
    if admin and _matches_any(x_api_key, [admin]):
        return Caller(ADMIN_NAME, is_admin=True)
    # Check every key (no early exit), then pick the matching name.
    matched = None
    for name, key in users:
        if hmac.compare_digest(x_api_key.encode("utf-8"), key.encode("utf-8")):
            matched = matched or name
    if matched is not None:
        return Caller(matched, is_admin=False)
    raise HTTPException(status_code=403, detail="invalid API key")


def require_admin_key(x_api_key: str | None = Header(default=None, alias=API_KEY_HEADER)) -> Caller:
    """Only the admin key."""
    if auth_disabled():
        return Caller(UNNAMED_KEY_USER, is_admin=True)
    admin = admin_key()
    if not admin:
        raise _not_configured()
    if not x_api_key:
        raise _unauthorized()
    if _matches_any(x_api_key, [admin]):
        return Caller(ADMIN_NAME, is_admin=True)
    raise HTTPException(status_code=403, detail="this action requires the admin API key")


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        entries = [e.strip() for e in forwarded.split(",") if e.strip()]
        if entries:
            return entries[-1]
    return request.client.host if request.client else "unknown"


def rate_limit_setting() -> tuple[int, float]:
    raw = (os.environ.get("SYNQ_RATE_LIMIT") or "").strip()
    if not raw:
        return DEFAULT_RATE_LIMIT
    try:
        count_s, window_s = raw.split("/", 1)
        count, window = int(count_s), float(window_s)
        if count < 1 or window <= 0:
            raise ValueError
        return count, window
    except ValueError:
        logger.warning("ignoring invalid SYNQ_RATE_LIMIT (expected '<count>/<seconds>'); using the default")
        return DEFAULT_RATE_LIMIT


def max_concurrent_jobs() -> int:
    raw = (os.environ.get("MAX_CONCURRENT_JOBS") or "").strip()
    try:
        value = int(raw) if raw else DEFAULT_MAX_CONCURRENT_JOBS
        return value if value >= 1 else DEFAULT_MAX_CONCURRENT_JOBS
    except ValueError:
        logger.warning("ignoring invalid MAX_CONCURRENT_JOBS; using the default")
        return DEFAULT_MAX_CONCURRENT_JOBS


class SlidingWindowLimiter:
    """In-memory, per-process sliding-window limiter. With several ECS tasks
    each task enforces its own window (documented in the README).

    Once per window, every client whose hits have all expired is dropped.
    Checking only the calling client would never drop one that doesn't
    come back, so memory would grow with every IP ever seen."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = {}
        self._last_sweep: float | None = None
        self._lock = threading.Lock()

    def _sweep(self, window_s: float, now: float) -> None:
        if self._last_sweep is None:
            self._last_sweep = now
        if now - self._last_sweep < window_s:
            return
        self._last_sweep = now
        # Hits are in time order, so the last one tells whether all expired.
        self._hits = {k: hits for k, hits in self._hits.items() if hits and hits[-1] > now - window_s}

    def hit(self, key: str, limit: int, window_s: float, now: float | None = None) -> float | None:
        """Records a hit for `key` if allowed. Returns None when allowed, or
        the number of seconds until the next hit would be allowed."""
        now = time.monotonic() if now is None else now
        with self._lock:
            self._sweep(window_s, now)
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - window_s:
                hits.popleft()
            if len(hits) >= limit:
                return max(0.0, hits[0] + window_s - now)
            hits.append(now)
            return None

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
            self._last_sweep = None


run_creation_limiter = SlidingWindowLimiter()


def enforce_run_creation_limits(request: Request, active_jobs: int) -> None:
    enforce_concurrency_cap(active_jobs)
    enforce_rate_limit(request)


def enforce_concurrency_cap(active_jobs: int) -> None:
    """Phase 3 (F) split this out: a plan-mode run counts against the cap
    only when it is approved, not when its plan is created."""
    cap = max_concurrent_jobs()
    if active_jobs >= cap:
        raise HTTPException(status_code=429,
                            detail=f"too many research runs in progress ({active_jobs}/{cap}); try again shortly",
                            headers={"Retry-After": "30"})


def enforce_rate_limit(request: Request) -> None:
    limit, window = rate_limit_setting()
    retry_after = run_creation_limiter.hit(client_ip(request), limit, window)
    if retry_after is not None:
        raise HTTPException(status_code=429,
                            detail=f"rate limit exceeded: at most {limit} research runs per {int(window)}s per client",
                            headers={"Retry-After": str(max(1, math.ceil(retry_after)))})
