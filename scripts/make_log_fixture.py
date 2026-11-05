"""Regenerate tasks/log-triage/files/app.log.

The log is a committed fixture; this script only exists so the fixture is reproducible and
its quirks (retries that repeat a request id, WARN lines, lines outside the incident window)
are documented in code rather than folklore.

    python scripts/make_log_fixture.py
"""
from __future__ import annotations

import random
from pathlib import Path

SERVICES = ["checkout", "search", "auth", "inventory", "notify"]
# Relative error weight per service inside the incident window.
ERROR_WEIGHT = {"checkout": 9, "search": 3, "auth": 5, "inventory": 2, "notify": 1}
MESSAGES = {
    "ERROR": ["upstream timeout", "connection reset", "5xx from dependency", "deadline exceeded"],
    "WARN": ["slow response", "retrying", "queue depth high"],
    "INFO": ["request ok", "cache hit", "health check ok"],
}


def main() -> None:
    rng = random.Random(20260115)
    lines: list[str] = []
    req = 5000
    for minute in range(60, 300):  # 01:00 .. 04:59
        hh, mm = divmod(minute, 60)
        in_window = 120 <= minute < 180  # 02:00 .. 02:59
        for _ in range(rng.randint(1, 2)):
            service = rng.choice(SERVICES)
            roll = rng.random()
            err_p = 0.08 + (0.05 * ERROR_WEIGHT[service] if in_window else 0.0)
            level = "ERROR" if roll < err_p else ("WARN" if roll < err_p + 0.15 else "INFO")
            req += 1
            ss = rng.randint(0, 50)
            msg = rng.choice(MESSAGES[level])
            lines.append(f"2026-01-15T{hh:02d}:{mm:02d}:{ss:02d}Z {level} {service} req={req} {msg}")
            # A failed request is retried and logs the same request id again.
            if level == "ERROR" and rng.random() < 0.45:
                for attempt in range(rng.randint(1, 2)):
                    lines.append(
                        f"2026-01-15T{hh:02d}:{mm:02d}:{ss + 2 + attempt:02d}Z ERROR {service} "
                        f"req={req} {msg} (retry {attempt + 1})"
                    )
    out = Path(__file__).resolve().parent.parent / "tasks" / "log-triage" / "files" / "app.log"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {len(lines)} lines to {out}")


if __name__ == "__main__":
    main()
