"""Fake inference engine — returns deterministic-looking AI-style responses
without any external dependency.  Simulates token counts and variable latency
so the profiler has realistic data to analyse."""
from __future__ import annotations

import asyncio
import random
import time
import uuid


_RESPONSES = [
    "The transformer architecture uses self-attention mechanisms to capture long-range dependencies.",
    "Gradient descent optimizes model weights by iteratively moving in the direction of steepest descent.",
    "Tokenization converts raw text into subword units compatible with the model vocabulary.",
    "Inference latency is dominated by matrix multiplications on the GPU memory bandwidth.",
    "Batch normalization stabilizes training by normalizing activations within each mini-batch.",
    "The attention head computes Q, K, V projections before computing scaled dot-product attention.",
    "Model quantization reduces precision from FP32 to INT8, improving throughput at acceptable accuracy loss.",
    "Speculative decoding drafts multiple tokens in parallel and verifies them with the main model.",
    "KV-cache reuse significantly reduces autoregressive decoding latency for long contexts.",
    "Retrieval-augmented generation supplements parametric memory with retrieved document chunks.",
]


async def fake_infer(prompt: str, max_tokens: int = 256, temperature: float = 0.7) -> dict:
    """
    Simulate model inference with realistic variable latency.

    Latency model:
      base_ms  ~  N(80, 20)       — network + framework overhead
      token_ms ~  max_tokens * U(0.5, 2.0)  — proportional to output length
    """
    base_ms = max(10.0, random.gauss(80, 20))
    token_ms = max_tokens * random.uniform(0.5, 2.0) * 0.1
    total_ms = base_ms + token_ms

    await asyncio.sleep(total_ms / 1000.0)

    # Pick a response and optionally blend two
    resp = random.choice(_RESPONSES)
    if temperature > 1.0:
        resp = resp + " " + random.choice(_RESPONSES)

    prompt_tokens = max(1, len(prompt.split()))
    completion_tokens = max(1, len(resp.split()))

    return {
        "model": "fake-llm-v1",
        "output": resp,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "latency_ms": round(total_ms, 3),
        "request_id": str(uuid.uuid4()),
    }
