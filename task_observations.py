"""Content-free measurements of a single real task, never benchmark estimates."""
import math
import time


class TaskMeasurements:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.started = clock()
        self.first_output_ms = None
        self.model_rounds = 0
        self.model_ms = 0
        self.tool_calls = 0
        self.tool_ms = 0
        self.cache_hits = 0
        self.repeated_reads_avoided = 0
        self.parallel_read_batches = 0
        self.tool_errors = 0

    def output(self, value):
        if value and self.first_output_ms is None:
            self.first_output_ms = self._ms(self.clock() - self.started)

    @staticmethod
    def _ms(seconds):
        return round(min(86_400_000, max(0, seconds * 1000)), 1) if math.isfinite(seconds) else 0

    def record(self, kind, elapsed=0, *, failed=False):
        # Strict vocabulary and numeric values; no arguments, URLs, file paths,
        # prompts, credentials or tool results are ever accepted here.
        if kind == "model":
            self.model_rounds += 1
            self.model_ms += self._ms(elapsed)
        elif kind == "tool":
            self.tool_calls += 1
            self.tool_ms += self._ms(elapsed)
            self.tool_errors += int(bool(failed))
        elif kind == "cache":
            self.cache_hits += 1
        elif kind == "read_suppressed":
            self.repeated_reads_avoided += 1
        elif kind == "parallel_reads":
            self.parallel_read_batches += 1

    def snapshot(self):
        return {"elapsed_ms": self._ms(self.clock() - self.started),
                "first_output_ms": self.first_output_ms,
                "model_rounds": self.model_rounds, "model_ms": round(self.model_ms, 1),
                "tool_calls": self.tool_calls, "tool_ms": round(self.tool_ms, 1),
                "cache_hits": self.cache_hits, "repeated_reads_avoided": self.repeated_reads_avoided,
                "parallel_read_batches": self.parallel_read_batches, "tool_errors": self.tool_errors,
                "note": "Observed on this device for this segment. First output may be progress text. Tool time sums concurrent calls; it is not wall time or a ChatGPT benchmark."}
