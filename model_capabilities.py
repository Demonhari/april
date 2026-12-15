"""Account catalog capabilities, with narrow documented compatibility fallbacks.

The account catalog determines model access. These defaults never add a model
to that catalog. Explicit catalog restrictions always win. ChatGPT's Ultra is a
product orchestration setting, not a Responses API reasoning.effort value.

Reviewed 2026-12-15:
https://developers.openai.com/api/docs/models/gpt-6.3-astra
https://developers.openai.com/api/docs/models/gpt-6.1-terra
https://developers.openai.com/api/docs/models/gpt-6-luna
https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations
https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference
https://developers.openai.com/api/docs/guides/deployment-checklist
https://developers.openai.com/api/docs/models/gpt-6.1-sol
https://developers.openai.com/api/docs/models/gpt-5.5
https://developers.openai.com/api/docs/models/gpt-6.2-astra
https://developers.openai.com/api/docs/models/gpt-6.2-sol
"""
import math
import re

EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
_STANDARD = ("low", "medium", "high", "xhigh", "max")
_KNOWN = {
    "gpt-6.3-astra": (_STANDARD, 1050000, 922000, 128000),
    "gpt-6.2-astra": (_STANDARD, 1050000, 922000, 128000),
    "gpt-6.2-sol": (_STANDARD, 1050000, 922000, 128000),
    "gpt-6.1-sol": (_STANDARD, 1050000, 922000, 128000),
    "gpt-6.1-terra": (("none", *_STANDARD), 1050000, None, 128000),
    "gpt-6-luna": (("none", *_STANDARD), 1050000, None, 128000),
    "gpt-5.5": (("none", "low", "medium", "high", "xhigh"), 1050000, 922000, 128000),
    "gpt-5.5-2026-04-23": (("none", "low", "medium", "high", "xhigh"), 1050000, 922000, 128000),
}
_LEVEL_FIELDS = ("supported_reasoning_levels", "supported_reasoning_efforts", "reasoning_levels")


def _number(value):
    return value if type(value) is int and 4096 <= value <= 4000000 else None


def _catalog_levels(row):
    """Return (present, validated values); a malformed declaration fails closed."""
    containers = [row]
    capabilities = row.get("capabilities")
    if isinstance(capabilities, dict):
        containers.append(capabilities)
    if any(c.get("supports_reasoning") is False or c.get("reasoning") is False for c in containers):
        return True, []
    for container in containers:
        for key in _LEVEL_FIELDS:
            if key in container:
                values = container[key]
                if not isinstance(values, list) or len(values) > 32:
                    return True, []
                values = [v.get("effort") if isinstance(v, dict) else v for v in values]
                return True, [e for e in EFFORTS if e in values]
        reasoning = container.get("reasoning")
        if isinstance(reasoning, dict) and "efforts" in reasoning:
            values = reasoning["efforts"]
            if not isinstance(values, list) or len(values) > 32:
                return True, []
            return True, [e for e in EFFORTS if e in values]
    return False, []


def public_model(row):
    """Return only UI-safe model metadata, excluding arbitrary provider fields."""
    if not isinstance(row, dict):
        raise ValueError("Invalid model catalog entry.")
    slug = row.get("slug")
    if not isinstance(slug, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,179}", slug):
        raise ValueError("Invalid model identifier.")
    label = row.get("display_name", row.get("label", slug))
    if not isinstance(label, str) or not label.strip():
        label = slug
    result = {"slug": slug, "label": re.sub(r"[\x00-\x1f\x7f]", "", label).strip()[:180]}
    known = _KNOWN.get(slug)
    present, levels = _catalog_levels(row)
    if present or known:
        result["reasoning_levels"] = levels if present else list(known[0])
        result["capabilities_source"] = "catalog" if present else "documented model defaults"
        default = row.get("default_reasoning_effort")
        if default in result["reasoning_levels"]:
            result["default_reasoning_effort"] = default
    # Do not forward a context value merely because it is a truthy string/bool.
    # An explicit malformed limit does not gain the larger documented default.
    for i, key in enumerate(("context_window", "max_input_tokens", "max_output_tokens"), 1):
        value = _number(row[key]) if key in row else (known[i] if known else None)
        if value is not None:
            result[key] = value
    return result


def reasoning_levels(model):
    if not isinstance(model, dict):
        return []
    return public_model(model).get("reasoning_levels", [])


def validate_effort(model, effort="auto"):
    """Return an exact API value or None; never map unsupported UI presets.

    Legacy internal callers without catalog metadata retain their historical
    low..xhigh contract. Production turns always supply their selected catalog
    row. Max requires confirmed model support; Ultra is never a wire value.
    """
    if not isinstance(effort, str) or effort not in ("auto", *EFFORTS):
        raise ValueError("Choose a supported thinking effort. Ultra is not an API effort.")
    if effort == "auto":
        return None
    levels = ["low", "medium", "high", "xhigh"] if model is None else reasoning_levels(model)
    if effort not in levels:
        raise ValueError("This model does not advertise that thinking effort. Choose Auto or another available level.")
    return effort


def estimate_tokens(text):
    """Conservative UTF-8 byte bound for text; no English-only chars/4 heuristic.

    Tokenizers encode variable byte sequences. One token per UTF-8 byte plus
    message framing deliberately overestimates ordinary text and works for
    Malayalam, Tamil, emoji and code without downloading a tokenizer.
    """
    return len(str(text).encode("utf-8")) + 16


def context_budget(model, overhead_tokens=0):
    """Budget transcript text after output, tools, personalization and margin.

    This is a client-side text budget, not an assertion of account entitlement
    or an exact multimodal tokenizer. Unknown catalog limits use a conservative
    128k window. Provider limits still apply; tools/files have separate bounds.
    """
    if type(overhead_tokens) is not int or overhead_tokens < 0:
        raise ValueError("Invalid context overhead.")
    public = public_model(model) if isinstance(model, dict) else {}
    window = public.get("context_window", 128000)
    output = min(25000, max(1024, window // 4))
    # Leave explicit room for tool schemas/results and task instructions added
    # after transcript assembly. Large models gain useful context, bounded for
    # local memory and wire size on Intel Macs.
    reserve = min(20000, window // 5) + overhead_tokens
    maximum = min(public.get("max_input_tokens", window), window - output)
    margin = max(512, math.ceil(maximum * .08))
    usable = min(700000, maximum - reserve - margin)
    return {"input_tokens": max(0, usable), "context_window": window,
            "output_reserve": output, "overhead_reserve": reserve,
            "safety_margin": margin, "estimator": "conservative UTF-8 text bound"}
