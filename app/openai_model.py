"""Optional OpenAI backend — only imported when USE_OPENAI=true."""
from __future__ import annotations

import time
import uuid

try:
    from openai import AsyncOpenAI
    _client: AsyncOpenAI | None = None

    def _get_client(api_key: str) -> AsyncOpenAI:
        global _client
        if _client is None:
            _client = AsyncOpenAI(api_key=api_key)
        return _client

except ImportError:
    _get_client = None  # type: ignore[assignment]


async def openai_infer(
    prompt: str,
    *,
    api_key: str,
    model: str = "gpt-4o-mini",
    max_tokens: int = 256,
    temperature: float = 0.7,
) -> dict:
    if _get_client is None:
        raise RuntimeError("openai package not installed")

    client = _get_client(api_key)
    t0 = time.perf_counter()

    response = await client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=max_tokens,
        temperature=temperature,
    )

    latency_ms = (time.perf_counter() - t0) * 1000
    choice = response.choices[0]

    return {
        "model": model,
        "output": choice.message.content or "",
        "prompt_tokens": response.usage.prompt_tokens if response.usage else 0,
        "completion_tokens": response.usage.completion_tokens if response.usage else 0,
        "latency_ms": round(latency_ms, 3),
        "request_id": response.id or str(uuid.uuid4()),
    }
