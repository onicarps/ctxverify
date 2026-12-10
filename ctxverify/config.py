"""Configuration, defaults and the starter manifest written by --init."""

from __future__ import annotations

import fnmatch
import json
import os

CONFIG_NAME = ".ctxverify.json"

DEFAULT_CONFIG = {
    "fail_on": "error",
    "tokens_per_word": 1.3,
    "max_listed": 50,
    "ignore": [
        ".git/**",
        "**/.git/**",
        "node_modules/**",
        "**/node_modules/**",
        "**/__pycache__/**",
        "venv/**",
        "**/venv/**",
        "**/.venv/**",
        "dist/**",
        "build/**",
    ],
    "severity": {
        "path.missing": "error",
        "path.prose-missing": "info",
        "path.root-absolute": "warning",
        "path.root-relative": "warning",
        "path.relative-to-ancestor": "info",
        "section.missing": "error",
        "budget.over": "warning",
        "budget.unmeasured": "info",
        "stage.no-output": "warning",
        "stage.output-missing": "info",
        "stage.no-verdict": "warning",
        "stage.check-missing": "info",
        "manifest.zero": "fatal",
    },
    "budget_tokens": None,
}

STARTER = {
    "$comment": "ctxverify settings. Delete any key to fall back to the default.",
    "fail_on": "error",
    "budget_tokens": None,
    "ignore": list(DEFAULT_CONFIG["ignore"]),
    "severity": dict(DEFAULT_CONFIG["severity"]),
}


def deep_merge(base, override):
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def load(root, explicit=None):
    """Load .ctxverify.json from the root, or the file given with --config."""
    path = explicit
    if path is None:
        candidate = os.path.join(root, CONFIG_NAME)
        if os.path.isfile(candidate):
            path = candidate
    if not path:
        return dict(DEFAULT_CONFIG), None
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    merged = deep_merge(DEFAULT_CONFIG, data)
    return merged, path


def write_starter(root, path=None):
    target = path or os.path.join(root, CONFIG_NAME)
    if os.path.exists(target):
        return target, False
    with open(target, "w", encoding="utf-8") as handle:
        json.dump(STARTER, handle, indent=2)
        handle.write("\n")
    return target, True


def ignored(relpath, patterns):
    relpath = relpath.replace(os.sep, "/")
    for pattern in patterns:
        if fnmatch.fnmatch(relpath, pattern):
            return True
        if pattern.startswith("**/") and fnmatch.fnmatch(relpath, pattern[3:]):
            return True
    return False


def severity_for(config, code):
    return config.get("severity", {}).get(code, "error")
