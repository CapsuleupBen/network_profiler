"""Pydantic request / response schemas for the inference API."""
from __future__ import annotations

from typing import Any, Optional
from pydantic import BaseModel, Field


class InferenceRequest(BaseModel):
    client_id: str = Field(..., description="Unique identifier for the calling client")
    prompt: str = Field(..., description="Text prompt sent to the model")
    model: Optional[str] = Field(None, description="Model name hint (ignored in fake mode)")
    max_tokens: int = Field(256, ge=1, le=4096)
    temperature: float = Field(0.7, ge=0.0, le=2.0)
    metadata: Optional[dict[str, Any]] = Field(None, description="Arbitrary caller metadata")


class InferenceResponse(BaseModel):
    client_id: str
    model: str
    output: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float
    request_id: str


class HealthResponse(BaseModel):
    status: str
    version: str
    uptime_seconds: float


class MetricsResponse(BaseModel):
    total_requests: int
    successful_requests: int
    failed_requests: int
    avg_latency_ms: float
    p95_latency_ms: float
    requests_per_second: float
    error_rate: float
