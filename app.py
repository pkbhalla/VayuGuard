"""FastAPI application entrypoint for VayuGuard (Vercel zero-config compatible)."""

from __future__ import annotations

import time
from collections import defaultdict
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from impact_engine import PlanResponse, UserProfile, generate_mitigation_plan

app = FastAPI(
    title="VayuGuard API",
    description="GenAI-powered winter smog and urban air pollution mitigation assistant.",
    version="1.0.0",
)

# Lightweight per-instance sliding window rate limiter (15 requests / 60s per IP)
RATE_LIMIT_MAX = 15
RATE_LIMIT_WINDOW_SEC = 60
_ip_request_log: dict[str, list[float]] = defaultdict(list)

PUBLIC_DIR = Path(__file__).parent / "public"


def _check_rate_limit(client_ip: str) -> None:
    now = time.monotonic()
    timestamps = _ip_request_log[client_ip]
    _ip_request_log[client_ip] = [t for t in timestamps if now - t < RATE_LIMIT_WINDOW_SEC]
    if len(_ip_request_log[client_ip]) >= RATE_LIMIT_MAX:
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded. Please wait a minute before generating another plan.",
        )
    _ip_request_log[client_ip].append(now)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        "connect-src 'self';"
    )
    return response


@app.get("/api/health")
async def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "vayuguard"}


@app.post("/api/plan", response_model=PlanResponse)
async def create_mitigation_plan(
    profile: UserProfile, request: Request, response: Response
) -> PlanResponse:
    forwarded_for = request.headers.get("x-forwarded-for", "")
    client_ip = (
        forwarded_for.split(",")[0].strip()
        if forwarded_for
        else (request.client.host if request.client else "unknown")
    )
    _check_rate_limit(client_ip)

    result = await generate_mitigation_plan(profile)
    # Cache identical responses on edge/browser for 5 minutes to save API quota
    response.headers["Cache-Control"] = "public, max-age=300"
    return result


@app.get("/")
async def serve_index():
    return FileResponse(PUBLIC_DIR / "index.html")


if PUBLIC_DIR.exists():
    app.mount("/", StaticFiles(directory=str(PUBLIC_DIR), html=True), name="static")