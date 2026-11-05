"""Simulated model profiles.

These are stand-ins, not measurements of any real model. Each profile fixes the handful of
properties that make a model behave differently *inside a harness*: how often a step comes out
right, how well it reviews work, what a token costs, how fast it reads and writes, how much it
thinks before answering, and how quickly accuracy decays as the context fills.

Prices are credits per one million tokens, with fresh input, cached input and output priced
apart (see ledger.py for why they are never summed).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelProfile:
    id: str
    accuracy: float  # chance a step of zero difficulty is done right in an empty context
    review_accuracy: float  # chance a review pass notices a fault that is there
    price_in: float  # credits / 1M fresh input tokens
    price_cached: float  # credits / 1M cached input tokens
    price_out: float  # credits / 1M output tokens
    ttft_s: float  # time to first token
    in_tps: float  # prompt ingestion, tokens per second
    out_tps: float  # generation, tokens per second
    reasoning_mult: float  # output multiplier for thinking that is generated and billed
    rot_per_100k: float  # accuracy lost per 100k tokens of context


MODELS: dict[str, ModelProfile] = {
    m.id: m
    for m in (
        ModelProfile("swift-s", 0.930, 0.80, 15.0, 1.5, 60.0, 0.4, 9000.0, 170.0, 1.0, 0.30),
        ModelProfile("core-m", 0.975, 0.92, 300.0, 30.0, 1500.0, 0.9, 6000.0, 85.0, 1.6, 0.18),
        ModelProfile("apex-l", 0.992, 0.97, 1500.0, 150.0, 7500.0, 2.2, 4000.0, 48.0, 2.6, 0.10),
    )
}


def get_model(model_id: str) -> ModelProfile:
    try:
        return MODELS[model_id]
    except KeyError:
        raise KeyError(f"unknown model {model_id!r}; known: {', '.join(MODELS)}") from None
