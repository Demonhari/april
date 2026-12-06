"""Parallelize only known read handlers, retaining barriers around actions."""
import asyncio
import json
import re


def immutable_read_key(call):
    """Cache only bounded analytic/workspace reads and commit-pinned Git reads."""
    raw = call.get("arguments")
    namespace = call.get("namespace") or str(call.get("name", "")).split(".")[0]
    cacheable = namespace in {"april", "workspace", "datasets"} or (
        namespace == "github" and isinstance(raw, str) and re.search(r'"ref"\s*:\s*"[0-9a-f]{40}"', raw))
    if cacheable and isinstance(raw, str) and len(raw) <= 200000:
        try:
            return json.dumps([call.get("namespace"), call.get("name"), json.loads(raw)], sort_keys=True, ensure_ascii=True)
        except (ValueError, TypeError, RecursionError):
            pass
    return None


def read_only_call(call, providers=()):
    namespace = call.get("namespace") or str(call.get("name", "")).split(".")[0]
    name = str(call.get("name", "")).split(".")[-1]
    if namespace in {"github", "workspace", "april", "knowledge", "datasets"}:
        return True  # These fixed namespaces contain no mutation handlers.
    if namespace == "live_info":
        return name in {"search_locations", "weather", "hourly_weather", "convert_currency", "search_images"}
    if namespace == "memory":
        return name == "source_statements"
    if namespace == "connected":
        return len(providers) == 1
    if namespace.startswith("connected_"):
        return namespace[len("connected_"):] in providers
    return False


async def read_batch(calls, execute):
    """Cancellation/error joins every child before the caller can finish."""
    tasks = [asyncio.create_task(execute(call)) for call in calls]
    try:
        return await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
