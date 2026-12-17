#!/usr/bin/env python3
"""Track which commit each project repo was scanned at, for knowledge refresh.

record_sources writes <workspace>/knowledge/.sources.json after a knowledge
build or refresh. detect_changes compares each repo's current HEAD with it.
Git is only read (rev-parse, diff); nothing here writes to a repo.

CLI:
  knowledge_sources.py record --workspace W     prints the JSON it wrote
  knowledge_sources.py changes --workspace W    prints detect_changes JSON
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from ds_common import REPO_KEYS, ConfigError, config_path, now_iso, read_json, write_json_atomic

SOURCES_REL = "knowledge/.sources.json"


def _git(path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(path), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def git_head(path) -> str | None:
    p = Path(path)
    if not p.is_dir():
        return None
    try:
        proc = _git(p, "rev-parse", "--verify", "--quiet", "HEAD")
    except OSError:
        return None
    if proc.returncode != 0:
        return None
    head = proc.stdout.strip()
    return head or None


def changed_paths(path, old: str, new: str) -> list[str]:
    """Paths (relative to the repo root) that differ between two commits.

    Raises ValueError if git can't diff them (for example, old was rewritten away).
    """
    try:
        proc = _git(path, "-c", "core.quotepath=off", "diff", "--name-only", old, new, "--")
    except OSError as exc:
        raise ValueError(f"git diff failed in {path}: {exc}") from exc
    if proc.returncode != 0:
        raise ValueError(f"git diff failed in {path}: {proc.stderr.strip()}")
    return [line for line in proc.stdout.splitlines() if line.strip()]


def _sources_path(workspace) -> Path:
    return Path(workspace) / SOURCES_REL


def _repo_paths(cfg: dict) -> list[tuple[str, str]]:
    repos = cfg.get("repos") or {}
    out = []
    for key in REPO_KEYS:
        value = repos.get(key)
        if value:
            out.append((key, str(value)))
    return out


def record_sources(workspace, cfg: dict, now: str | None = None) -> dict:
    data = {
        "scannedAt": now or now_iso(),
        "repos": {key: {"path": path, "head": git_head(path)} for key, path in _repo_paths(cfg)},
    }
    write_json_atomic(_sources_path(workspace), data)
    return data


def _previous_repos(workspace) -> dict:
    src = _sources_path(workspace)
    if not src.is_file():
        return {}
    try:
        data = read_json(src)
    except (OSError, ValueError):
        return {}
    if isinstance(data, dict) and isinstance(data.get("repos"), dict):
        return data["repos"]
    return {}


def detect_changes(workspace, cfg: dict) -> dict:
    previous = _previous_repos(workspace)
    result = {}
    for key, path in _repo_paths(cfg):
        prev = previous.get(key)
        if not isinstance(prev, dict):
            prev = None
        old = prev.get("head") if prev else None
        entry = {"status": "", "old": old, "new": None, "paths": []}
        if not Path(path).is_dir():
            entry["status"] = "missing"
        else:
            head = git_head(path)
            entry["new"] = head
            if head is None:
                entry["status"] = "not_git"
            elif prev is None or not old or prev.get("path") != path:
                entry["status"] = "new"
            elif old == head:
                entry["status"] = "unchanged"
            else:
                entry["status"] = "changed"
                try:
                    entry["paths"] = changed_paths(path, old, head)
                except ValueError as exc:
                    entry["error"] = str(exc)
        result[key] = entry
    return result


def load_repos_config(workspace) -> dict:
    """Read <workspace>/.ds/config.json, needing only its "repos" object.

    validate_config is not run: /ds:init writes a config whose Trello or Jira ids are
    still null when a connection is missing, and the knowledge base is built anyway.
    """
    path = config_path(workspace)
    if not path.is_file():
        raise ConfigError(f"No config at {path}. Run /ds:init first.")
    try:
        cfg = read_json(path)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(cfg, dict) or not isinstance(cfg.get("repos"), dict):
        raise ConfigError(f"{path} has no repos object")
    return cfg


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="knowledge_sources.py", description="Track repo HEADs for knowledge refresh.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (("record", "write knowledge/.sources.json"), ("changes", "print what changed since the last record")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--workspace", required=True)
    args = parser.parse_args(argv)

    try:
        cfg = load_repos_config(args.workspace)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 1
    if args.command == "record":
        data = record_sources(args.workspace, cfg)
    else:
        data = detect_changes(args.workspace, cfg)
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
