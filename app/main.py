"""FastAPI inference server — entry point."""
from __future__ import annotations

import sys
import time
import uuid
from contextlib import asynccontextmanager
from typing import Optional

import uvicorn
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import settings
from app.fake_model import fake_infer
from app.logging_utils import get_metrics, get_recent_logs, log_request, server_uptime
from app.schemas import (
    HealthResponse,
    InferenceRequest,
    InferenceResponse,
    MetricsResponse,
)

# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    print(f"[server] Starting AI Inference Network Profiler  (OpenAI={settings.use_openai})")
    yield
    print("[server] Shutting down.")


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(
    title="AI Inference Network Profiler",
    description="Fake-model inference server with structured logging for network profiling.",
    version="1.0.0",
    lifespan=lifespan,
)

# Static files & templates for the built-in dashboard
templates = Jinja2Templates(directory="dashboard/templates")
app.mount("/static", StaticFiles(directory="dashboard/static"), name="static")


# ---------------------------------------------------------------------------
# Middleware — attach request size
# ---------------------------------------------------------------------------

@app.middleware("http")
async def request_size_middleware(request: Request, call_next):
    body = await request.body()
    request.state.body = body
    request.state.request_bytes = len(body)
    response = await call_next(request)
    return response


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _run_inference(req: InferenceRequest) -> dict:
    """Dispatch to the real or fake model."""
    if settings.use_openai and settings.openai_api_key:
        from app.openai_model import openai_infer
        return await openai_infer(
            req.prompt,
            api_key=settings.openai_api_key,
            model=req.model or settings.openai_model,
            max_tokens=req.max_tokens,
            temperature=req.temperature,
        )
    return await fake_infer(req.prompt, req.max_tokens, req.temperature)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/health", response_model=HealthResponse, tags=["ops"])
async def health():
    return HealthResponse(
        status="ok",
        version="1.0.0",
        uptime_seconds=server_uptime(),
    )


@app.get("/metrics", response_model=MetricsResponse, tags=["ops"])
async def metrics():
    return MetricsResponse(**get_metrics())


@app.get("/logs", tags=["ops"])
async def logs(limit: int = 100):
    """Return the last *limit* request log records as JSON."""
    return JSONResponse(content=get_recent_logs(limit))


@app.post("/infer", response_model=InferenceResponse, tags=["inference"])
async def infer(request: Request, payload: InferenceRequest):
    t0 = time.perf_counter()
    req_id = str(uuid.uuid4())
    error_msg: Optional[str] = None
    status_code = 200

    try:
        result = await _run_inference(payload)
    except Exception as exc:
        error_msg = str(exc)
        status_code = 500
        latency_ms = (time.perf_counter() - t0) * 1000
        log_request(
            request_id=req_id,
            client_id=payload.client_id,
            route="/infer",
            method="POST",
            status_code=status_code,
            latency_ms=latency_ms,
            request_bytes=getattr(request.state, "request_bytes", 0),
            response_bytes=0,
            error=error_msg,
        )
        raise HTTPException(status_code=500, detail=error_msg)

    latency_ms = (time.perf_counter() - t0) * 1000
    response_obj = InferenceResponse(
        client_id=payload.client_id,
        model=result["model"],
        output=result["output"],
        prompt_tokens=result["prompt_tokens"],
        completion_tokens=result["completion_tokens"],
        latency_ms=latency_ms,
        request_id=result["request_id"],
    )
    response_bytes = len(response_obj.model_dump_json().encode())

    log_request(
        request_id=req_id,
        client_id=payload.client_id,
        route="/infer",
        method="POST",
        status_code=status_code,
        latency_ms=latency_ms,
        request_bytes=getattr(request.state, "request_bytes", 0),
        response_bytes=response_bytes,
        extra={
            "prompt_tokens": result["prompt_tokens"],
            "completion_tokens": result["completion_tokens"],
            "model": result["model"],
        },
    )

    return response_obj


@app.get("/", response_class=HTMLResponse, tags=["dashboard"])
async def dashboard(request: Request):
    """Serve the live dashboard."""
    metrics_data = get_metrics()
    recent = get_recent_logs(200)
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "metrics": metrics_data,
            "logs": recent,
            "uptime": server_uptime(),
        },
    )


# ---------------------------------------------------------------------------
# CLI entry-point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=settings.server_host,
        port=settings.server_port,
        log_level=settings.log_level.lower(),
        reload=False,
    )
