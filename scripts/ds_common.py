"""Shared helpers for the ds plugin: JSON io, config load and validation, plugin-repo check.

CLI:
  python3 ds_common.py validate --workspace W   -> prints OK (exit 0) or one error per line (exit 1)
  python3 ds_common.py is-plugin-repo PATH      -> prints yes (exit 0) or no (exit 1)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PLUGIN_NAME = "ds"
CONFIG_REL = ".ds/config.json"
REPO_KEYS = ("mobile", "fe", "be", "pencil", "docs")
LIST_KEYS = ("tasks", "bugs", "inProgress", "testing", "release", "notes")
PRIORITY_VALUES = ("This Week", "Next Week", "This Month", "Next Month")


class ConfigError(Exception):
    """Config is missing, is not valid JSON, or fails validate_config.

    `errors` holds one message per problem (the CLI prints one per line).
    """

    def __init__(self, message: str, errors: list[str] | None = None):
        super().__init__(message)
        self.errors = list(errors) if errors else [message]


def read_json(path) -> Any:
    with open(str(path), "r", encoding="utf-8") as fh:
        return json.load(fh)


def write_json_atomic(path, data) -> None:
    """Write JSON (UTF-8, indent=2, ensure_ascii=False) via a temp file and os.replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def now_iso() -> str:
    """Current UTC time as YYYY-MM-DDTHH:MM:SSZ."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def config_path(workspace) -> Path:
    return Path(workspace) / CONFIG_REL


def _get(cfg: Any, keys: tuple) -> Any:
    node = cfg
    for key in keys:
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return node


def _require_str(cfg: dict, keys: tuple, errors: list[str]) -> None:
    value = _get(cfg, keys)
    if not isinstance(value, str) or not value.strip():
        errors.append("%s is required" % ".".join(keys))


def _require_exact_keys(cfg: dict, keys: tuple, errors: list[str]) -> bool:
    value = _get(cfg, keys)
    if not isinstance(value, dict) or set(value.keys()) != set(PRIORITY_VALUES):
        errors.append(
            "%s must have exactly these keys: %s" % (".".join(keys), ", ".join(PRIORITY_VALUES))
        )
        return False
    return True


def validate_config(cfg: dict) -> list[str]:
    """Return [] when cfg is valid, else one message per problem, naming the dotted key."""
    if not isinstance(cfg, dict):
        return ["config must be a JSON object"]
    errors: list[str] = []

    version = cfg.get("version")
    if type(version) is not int or version != 1:
        errors.append("version must be 1")

    _require_str(cfg, ("repos", "docs"), errors)
    repos = cfg.get("repos")
    if isinstance(repos, dict):
        for key in REPO_KEYS:
            value = repos.get(key)
            if key != "docs" and value is not None and not isinstance(value, str):
                errors.append("repos.%s must be a path or null" % key)

    _require_str(cfg, ("productOwner", "name"), errors)
    _require_str(cfg, ("productOwner", "trelloMemberId"), errors)

    _require_str(cfg, ("trello", "boardId"), errors)
    for key in LIST_KEYS:
        _require_str(cfg, ("trello", "lists", key, "id"), errors)
    _require_str(cfg, ("trello", "fields", "priority", "id"), errors)
    if _require_exact_keys(cfg, ("trello", "fields", "priority", "options"), errors):
        for value in PRIORITY_VALUES:
            _require_str(cfg, ("trello", "fields", "priority", "options", value), errors)
    _require_str(cfg, ("trello", "fields", "buildVersion", "id"), errors)

    _require_str(cfg, ("jira", "projectKey"), errors)

    if _require_exact_keys(cfg, ("priorityMap",), errors):
        for value in PRIORITY_VALUES:
            _require_str(cfg, ("priorityMap", value, "jira"), errors)
            _require_str(cfg, ("priorityMap", value, "release"), errors)

    return errors


def load_config(workspace) -> dict:
    """Read and validate <workspace>/.ds/config.json. Raises ConfigError."""
    path = config_path(workspace)
    if not path.is_file():
        raise ConfigError("No config at %s. Run /ds:init first." % path)
    try:
        cfg = read_json(path)
    except OSError as exc:
        raise ConfigError("cannot read %s: %s" % (path, exc))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ConfigError("%s is not valid JSON: %s" % (path, exc))
    errors = validate_config(cfg)
    if errors:
        raise ConfigError("%s is invalid: %s" % (path, "; ".join(errors)), errors)
    return cfg


def is_plugin_repo(path) -> bool:
    """True when <path>/.claude-plugin/plugin.json exists and names this plugin."""
    manifest = Path(path) / ".claude-plugin" / "plugin.json"
    if not manifest.is_file():
        return False
    try:
        data = read_json(manifest)
    except (OSError, ValueError, UnicodeDecodeError):
        return False
    return isinstance(data, dict) and data.get("name") == PLUGIN_NAME


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="ds_common.py", description="ds shared helpers")
    sub = parser.add_subparsers(dest="command")
    sub.required = True
    p_validate = sub.add_parser("validate", help="validate <workspace>/.ds/config.json")
    p_validate.add_argument("--workspace", required=True)
    p_repo = sub.add_parser("is-plugin-repo", help="exit 0 if PATH is the ds plugin repo")
    p_repo.add_argument("path")
    args = parser.parse_args(argv)

    if args.command == "validate":
        try:
            load_config(args.workspace)
        except ConfigError as exc:
            for line in exc.errors:
                print(line)
            return 1
        print("OK")
        return 0

    if is_plugin_repo(args.path):
        print("yes")
        return 0
    print("no")
    return 1


if __name__ == "__main__":
    sys.exit(main())
