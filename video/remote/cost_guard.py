"""Configurable resource/cost guard for remote production."""
from __future__ import annotations

import os
import time


class CostLimitExceeded(RuntimeError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


class CostGuard:
    def __init__(self, *, max_kimi_calls=12, max_kimi_tokens=100000,
                 max_asset_bytes=500 * 1024 * 1024, max_artifact_bytes=1024 ** 3,
                 max_runtime_seconds=3600, max_render_seconds=1800,
                 max_correction_iterations=2, clock=None):
        self.limits = {
            "kimi_calls": max_kimi_calls, "kimi_tokens": max_kimi_tokens,
            "asset_bytes": max_asset_bytes, "artifact_bytes": max_artifact_bytes,
            "runtime_seconds": max_runtime_seconds, "render_seconds": max_render_seconds,
            "correction_iterations": max_correction_iterations,
        }
        self.usage = {key: 0 for key in self.limits}
        self.clock = clock or time.monotonic
        self.started = self.clock()

    @classmethod
    def from_environ(cls, environ=None):
        env = dict(os.environ if environ is None else environ)
        def integer(name, default):
            return int(env.get(name, default))
        return cls(
            max_kimi_calls=integer("COST_MAX_KIMI_CALLS", 12),
            max_kimi_tokens=integer("COST_MAX_KIMI_TOKENS", 100000),
            max_asset_bytes=integer("COST_MAX_ASSET_BYTES", 500 * 1024 * 1024),
            max_artifact_bytes=integer("COST_MAX_ARTIFACT_BYTES", 1024 ** 3),
            max_runtime_seconds=integer("COST_MAX_RUNTIME_SECONDS", 3600),
            max_render_seconds=integer("COST_MAX_RENDER_SECONDS", 1800),
            max_correction_iterations=integer("COST_MAX_CORRECTIONS", 2),
        )

    def _add(self, resource, amount):
        if amount < 0:
            raise ValueError("usage_amount_invalid")
        self.usage[resource] += amount
        self.usage["runtime_seconds"] = self.clock() - self.started
        for name in ("runtime_seconds", resource):
            if self.usage[name] > self.limits[name]:
                raise CostLimitExceeded(
                    f"COST_LIMIT_{name.upper()}",
                    f"Remote job paused: configured {name} limit exceeded.",
                )

    def kimi(self, calls=1, tokens=0):
        self._add("kimi_calls", calls)
        self._add("kimi_tokens", tokens)

    def assets(self, byte_count):
        self._add("asset_bytes", byte_count)

    def artifacts(self, byte_count):
        self._add("artifact_bytes", byte_count)

    def rendering(self, seconds):
        self._add("render_seconds", seconds)

    def correction(self):
        self._add("correction_iterations", 1)

    def restore(self, usage):
        for name in self.limits:
            value = usage.get(name, 0)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
                self.usage[name] = max(self.usage[name], value)

    def report(self):
        self.usage["runtime_seconds"] = self.clock() - self.started
        return {"limits": dict(self.limits), "usage": dict(self.usage)}
