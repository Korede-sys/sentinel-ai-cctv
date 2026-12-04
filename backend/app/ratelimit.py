"""Tiny dependency-free sliding-window rate limiter (per IP, per route group)."""
import time
import threading
from collections import defaultdict, deque
from fastapi import Request, HTTPException, status

_lock = threading.Lock()
_hits = defaultdict(deque)


def rate_limit(key_prefix: str, max_requests: int, window_seconds: int):
    def dependency(request: Request):
        ip = request.client.host if request.client else "unknown"
        key = f"{key_prefix}:{ip}"
        now = time.time()
        with _lock:
            q = _hits[key]
            while q and now - q[0] > window_seconds:
                q.popleft()
            if len(q) >= max_requests:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many requests, slow down.",
                )
            q.append(now)
    return dependency


# Stricter limiter for login to blunt brute-force attempts
login_rate_limit = rate_limit("login", max_requests=5, window_seconds=60)
# Looser general-purpose limiter for the rest of the API
api_rate_limit = rate_limit("api", max_requests=120, window_seconds=60)
