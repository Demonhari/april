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


def tool_result_failed(call, result):
    if not isinstance(result, dict):
        return False
    if result.get("error") or result.get("status") in {"failed", "unavailable"}:
        return True
    namespace = call.get("namespace") or str(call.get("name", "")).split(".")[0]
    if namespace == "connected_search":
        coverage = result.get("coverage")
        return isinstance(coverage, dict) and bool(coverage.get("failed")) and coverage.get("searched") == []
    return False


class ReadFailureGuard:
    """Stop loops of identical failed reads without retrying or caching success."""
    def __init__(self, providers=()):
        self.providers = tuple(providers)
        self.failures = {}

    def key(self, call):
        if not read_only_call(call, self.providers):
            # Unified searches fan out internally. Validate their explicit
            # provider scope here, without admitting them to read_batch (four
            # aggregate calls could otherwise start sixteen provider reads).
            from connected_search import search_plan, is_search_call, SearchError
            if not is_search_call(call):return None
            try:search_plan(call, self.providers)
            except (SearchError, ValueError, TypeError):return None
        raw = call.get("arguments", "{}")
        if not isinstance(raw, str) or len(raw) > 200000:
            return None
        try:
            args = json.loads(raw)
            if not isinstance(args, dict):
                return None
            namespace = call.get("namespace") or str(call.get("name", "")).split(".")[0]
            name = str(call.get("name", "")).split(".")[-1]
            return json.dumps([namespace, name, args], sort_keys=True, ensure_ascii=True)
        except (ValueError, TypeError, RecursionError):
            return None

    def blocked(self, call):
        return self.failures.get(self.key(call), 0) >= 2

    def observe(self, call, result):
        key = self.key(call)
        if key is None:
            return
        if tool_result_failed(call, result):
            self.failures[key] = min(2, self.failures.get(key, 0) + 1)
        else:
            self.failures.pop(key, None)

    def reset(self):
        self.failures.clear()
