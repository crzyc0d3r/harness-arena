"""Usage accounting for one run: tokens, credits, and a virtual clock.

Two conventions matter more than they look:

* Fresh input, cached input and output are kept apart and never summed. A cached read is the
  same prompt read again, not new input; adding it to fresh input makes a cache-friendly harness
  look like the most expensive one in the table.
* Output means the whole generation, thinking included. Counting only the visible text makes a
  heavy-reasoning configuration look cheap by a factor it has not earned.

Time is simulated, so a five-run matrix finishes in milliseconds and is identical on every
machine. Each model call advances the clock by time-to-first-token + prompt ingestion +
generation; each tool call by a small fixed cost. When the clock passes the task's time cap the
ledger raises `TimeCapExceeded`: the runner cancels the run and grades whatever is on disk.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from .models import ModelProfile

TOOL_CALL_S = 0.15


class TimeCapExceeded(Exception):
    """The run's virtual clock passed the task's time cap."""


@dataclass
class Usage:
    fresh_in: int = 0
    cached_in: int = 0
    out: int = 0
    model_calls: int = 0
    tool_calls: int = 0
    tool_calls_failed: int = 0
    wall_s: float = 0.0

    def as_dict(self) -> dict:
        d = asdict(self)
        d["wall_s"] = round(self.wall_s, 2)
        return d


class Ledger:
    def __init__(self, model: ModelProfile, time_cap_s: float) -> None:
        self.model = model
        self.time_cap_s = float(time_cap_s)
        self.usage = Usage()
        self.timed_out = False

    def _advance(self, seconds: float) -> None:
        self.usage.wall_s += seconds
        if self.usage.wall_s > self.time_cap_s:
            self.usage.wall_s = self.time_cap_s
            self.timed_out = True
            raise TimeCapExceeded(f"time cap of {self.time_cap_s:.0f}s reached")

    def model_call(self, fresh_in: int, cached_in: int, out: int, jitter: float = 1.0) -> None:
        """Bill one model call and advance the clock. The call's input is billed even if the
        cap cancels it mid-generation; its output is billed too, because it was generated."""
        m = self.model
        self.usage.model_calls += 1
        self.usage.fresh_in += int(fresh_in)
        self.usage.cached_in += int(cached_in)
        self.usage.out += int(out)
        # Cached prefix is ingested roughly ten times faster than fresh prompt.
        ingest = (fresh_in + cached_in / 10.0) / m.in_tps
        self._advance((m.ttft_s + ingest + out / m.out_tps) * jitter)

    def tool_call(self, ok: bool = True) -> None:
        self.usage.tool_calls += 1
        if not ok:
            self.usage.tool_calls_failed += 1
        self._advance(TOOL_CALL_S)

    @property
    def cost(self) -> float:
        m, u = self.model, self.usage
        return (u.fresh_in * m.price_in + u.cached_in * m.price_cached + u.out * m.price_out) / 1_000_000
