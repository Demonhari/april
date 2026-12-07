"""Parallelize only known read handlers, retaining barriers around actions."""
import asyncio
import json
import re


def immutable_read_key(call):
    """Cache only bounded analytic/workspace reads and commit-pinned Git reads."""
    raw = call.get("arguments")
    namespace = call.get("namespace") or str(call.get("name", "")).split(".")[0]
    if not isinstance(raw, str) or len(raw) > 200000:
        return None
    try:
        args = json.loads(raw)
        if not isinstance(args, dict):
            return None
        name = str(call.get("name", "")).split(".")[-1]
        cacheable = namespace in {"april", "workspace", "datasets"}
        if namespace == "github":
            ref = args.get("ref")
            # A nested/quoted ref is not a pin. Root inspection also returns
            # mutable repository status, even when the source ref is pinned.
            cacheable = (isinstance(ref, str) and re.fullmatch(r"[0-9a-fA-F]{40}", ref)
                         and (name in {"read_file_lines", "list_repository_tree", "search_repository"}
                              or name == "read_repository" and bool(args.get("path"))))
        if cacheable:
            return json.dumps([namespace, name, args], sort_keys=True, ensure_ascii=True)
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
