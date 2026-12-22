"""Gemini's response schema refuses an enum with an empty member ("enum[0]: cannot be empty"): the first paid
counters call failed on it at the API, after every stubbed test had passed. Check every digest model offline."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import digest_counters  # noqa: E402
import digest_facts  # noqa: E402
import digest_style  # noqa: E402


def _enums(node, path=""):
    if isinstance(node, dict):
        if "enum" in node:
            yield path, node["enum"]
        for k, v in node.items():
            yield from _enums(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _enums(v, f"{path}[{i}]")


def _models():
    out = []
    for mod in (digest_counters, digest_facts, digest_style):
        for name in dir(mod):
            obj = getattr(mod, name)
            if isinstance(obj, type) and hasattr(obj, "model_json_schema") and obj.__module__ == mod.__name__:
                out.append((f"{mod.__name__}.{name}", obj))
    return out


def test_no_empty_enum_member():
    models = _models()
    assert models
    for name, model in models:
        for path, members in _enums(model.model_json_schema()):
            assert members and all(isinstance(m, str) and m != "" for m in members), (name, path, members)
