"""Traffic scenario definitions.

Each scenario is a dataclass that controls timing, payload, and error-injection
behaviour for one simulated client.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Optional


_PROMPTS = [
    "Explain how transformer attention works.",
    "What is the difference between CUDA cores and tensor cores?",
    "Describe the FP8 data format and its advantages for inference.",
    "How does KV-cache work in large language model inference?",
    "What is speculative decoding?",
    "Explain PagedAttention in vLLM.",
    "How does quantization affect model accuracy?",
    "Describe the NCCL all-reduce collective operation.",
    "What is inflight batching in inference servers?",
    "Explain the roofline model for GPU performance analysis.",
]

_BAD_PAYLOADS = [
    {},                                  # missing required fields
    {"client_id": "bad", "prompt": ""},  # empty prompt
    {"client_id": "bad"},                # missing prompt
    "not-json-at-all",                   # will force a 422
]


@dataclass
class ScenarioConfig:
    name: str
    min_delay_s: float        # minimum inter-request delay (seconds)
    max_delay_s: float        # maximum inter-request delay (seconds)
    error_fraction: float     # fraction of requests to deliberately make bad
    max_tokens_range: tuple[int, int] = (64, 512)
    temperature_range: tuple[float, float] = (0.2, 1.2)
    extra_meta: dict = field(default_factory=dict)


SCENARIOS: dict[str, ScenarioConfig] = {
    "normal": ScenarioConfig(
        name="normal",
        min_delay_s=0.2,
        max_delay_s=1.5,
        error_fraction=0.02,
    ),
    "burst": ScenarioConfig(
        name="burst",
        min_delay_s=0.0,
        max_delay_s=0.05,
        error_fraction=0.05,
        extra_meta={"burst": True},
    ),
    "slow": ScenarioConfig(
        name="slow",
        min_delay_s=2.0,
        max_delay_s=8.0,
        error_fraction=0.01,
        extra_meta={"slow_client": True},
    ),
    "suspicious": ScenarioConfig(
        name="suspicious",
        min_delay_s=0.01,
        max_delay_s=0.1,
        error_fraction=0.0,
        max_tokens_range=(4096, 4096),   # always max tokens — resource exhaustion signal
        extra_meta={"suspicious": True, "repeated_prompt": True},
    ),
    "mixed": ScenarioConfig(
        name="mixed",
        min_delay_s=0.05,
        max_delay_s=3.0,
        error_fraction=0.08,
    ),
}


def get_scenario(mode: str) -> ScenarioConfig:
    if mode not in SCENARIOS:
        raise ValueError(f"Unknown traffic mode '{mode}'. Choose from: {list(SCENARIOS)}")
    return SCENARIOS[mode]


def build_payload(client_id: str, scenario: ScenarioConfig, request_index: int) -> tuple[dict | str, bool]:
    """Return (payload, is_bad_request)."""
    is_bad = random.random() < scenario.error_fraction
    if is_bad:
        bad = random.choice(_BAD_PAYLOADS)
        return bad, True

    # Suspicious clients always repeat the same prompt
    if scenario.extra_meta.get("repeated_prompt"):
        prompt = _PROMPTS[0]
    else:
        prompt = random.choice(_PROMPTS)

    max_tokens = random.randint(*scenario.max_tokens_range)
    temperature = round(random.uniform(*scenario.temperature_range), 2)

    return {
        "client_id": client_id,
        "prompt": prompt,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "metadata": {
            "scenario": scenario.name,
            "request_index": request_index,
            **scenario.extra_meta,
        },
    }, False
