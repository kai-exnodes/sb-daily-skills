"""Trello REST helper for ds: board info, snapshot, #idShort lookup, safe description append.

Key and token come only from TRELLO_API_KEY / TRELLO_TOKEN. They are never written to
disk, printed, or included in error messages.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from ds_common import LIST_KEYS

API = "https://api.trello.com/1"
TIMEOUT = 30
RETRY_DELAYS = (1, 2, 4)

# Specific keys first, generic ones last, so "TESTING & COMPLETE" is never taken as tasks.
_GUESS_ORDER = (
    ("inProgress", ("PROGRESS",)),
    ("testing", ("TEST", "COMPLETE")),
    ("release", ("RELEASE",)),
    ("notes", ("NOTE",)),
    ("bugs", ("BUG",)),
    ("tasks", ("TASK",)),
)


class TrelloError(Exception):
    pass


class _Retryable(Exception):
    pass


class TrelloClient:
    def __init__(self, key: str, token: str, opener=None, sleep=time.sleep):
        self._key = key
        self._token = token
        self._opener = opener or urllib.request.urlopen
        self._sleep = sleep

    @classmethod
    def from_env(cls) -> "TrelloClient":
        key = os.environ.get("TRELLO_API_KEY", "").strip()
        token = os.environ.get("TRELLO_TOKEN", "").strip()
        if not key or not token:
            raise TrelloError(
                "TRELLO_API_KEY and TRELLO_TOKEN must be set in the environment "
                "(https://trello.com/power-ups/admin), then restart Claude Code")
        return cls(key, token)

    # -- internals -------------------------------------------------------

    def _redact(self, text: str) -> str:
        for secret in (self._key, self._token):
            if secret:
                text = text.replace(secret, "***")
        return text

    def _auth_query(self) -> str:
        return urllib.parse.urlencode({"key": self._key, "token": self._token})

    def _send(self, label: str, request: urllib.request.Request) -> bytes:
        """Send with retries on 429, 5xx and network errors. label never holds secrets."""
        attempt = 0
        while True:
            try:
                return self._send_once(label, request)
            except _Retryable as exc:
                if attempt >= len(RETRY_DELAYS):
                    raise TrelloError(self._redact(
                        "%s failed after %d attempts: %s" % (label, attempt + 1, exc))) from None
                self._sleep(RETRY_DELAYS[attempt])
                attempt += 1

    def _send_once(self, label: str, request: urllib.request.Request) -> bytes:
        try:
            response = self._opener(request, timeout=TIMEOUT)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:200].strip()
            except Exception:
                detail = ""
            message = "HTTP %d" % exc.code + (" %s" % detail if detail else "")
            if exc.code == 429 or exc.code >= 500:
                raise _Retryable(self._redact(message)) from None
            raise TrelloError(self._redact("%s failed: %s" % (label, message))) from None
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise _Retryable(self._redact("network error: %s" % reason)) from None
        try:
            status = getattr(response, "status", None) or getattr(response, "code", 200)
            body = response.read()
        finally:
            close = getattr(response, "close", None)
            if close:
                close()
        if status == 429 or status >= 500:
            raise _Retryable("HTTP %d" % status)
        if status >= 400:
            raise TrelloError("%s failed: HTTP %d" % (label, status))
        return body

    @staticmethod
    def _encode(params: dict) -> dict:
        out = {}
        for k, v in params.items():
            if v is None:
                continue
            out[k] = ("true" if v else "false") if isinstance(v, bool) else str(v)
        return out

    def _json(self, label: str, body: bytes) -> Any:
        if not body:
            return None
        try:
            return json.loads(body.decode("utf-8"))
        except ValueError:
            raise TrelloError("%s returned invalid JSON" % label) from None

    # -- public ----------------------------------------------------------

    def get(self, path: str, **params) -> Any:
        query = urllib.parse.urlencode(self._encode(params))
        url = API + path + "?" + (query + "&" if query else "") + self._auth_query()
        label = "GET " + path
        req = urllib.request.Request(url, method="GET", headers={"Accept": "application/json"})
        return self._json(label, self._send(label, req))

    def put(self, path: str, **params) -> Any:
        url = API + path + "?" + self._auth_query()
        data = urllib.parse.urlencode(self._encode(params)).encode("utf-8")
        label = "PUT " + path
        req = urllib.request.Request(url, data=data, method="PUT", headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        })
        return self._json(label, self._send(label, req))

    def download(self, url: str, dest: Path) -> Path:
        dest = Path(dest)
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        headers = {}
        if host == "trello.com" or host.endswith(".trello.com"):
            headers["Authorization"] = 'OAuth oauth_consumer_key="%s", oauth_token="%s"' % (
                self._key, self._token)
        label = "download " + urllib.parse.urlsplit(url).path
        req = urllib.request.Request(url, method="GET", headers=headers)
        body = self._send(label, req)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        tmp.write_bytes(body)
        os.replace(str(tmp), str(dest))
        return dest


def parse_board_ref(ref: str) -> str:
    """Board URL -> short link; anything else (an id or short link) passes through."""
    ref = ref.strip()
    m = re.search(r"trello\.com/b/([A-Za-z0-9]+)", ref)
    return m.group(1) if m else ref


_TITLE = re.compile(r"^\s*\[([^\]]*)\]\s*(.*)$", re.S)


def parse_title(name: str) -> dict:
    """"[Platform • Module] Title" -> {"platform","module","title"}."""
    m = _TITLE.match(name or "")
    if not m:
        return {"platform": None, "module": None, "title": (name or "").strip()}
    parts = [p.strip() for p in re.split(r"[•·]", m.group(1)) if p.strip()]
    title = m.group(2).strip()
    if not parts:
        return {"platform": None, "module": None, "title": title}
    if len(parts) == 1:
        return {"platform": None, "module": parts[0], "title": title}
    return {"platform": parts[0], "module": " • ".join(parts[1:]), "title": title}


def guess_list_mapping(lists: list[dict]) -> dict:
    """LIST_KEYS -> {"id","name"} or None. Each list is used for at most one key."""
    result = {key: None for key in LIST_KEYS}
    used = set()
    for key, keywords in _GUESS_ORDER:
        for lst in lists:
            if lst["id"] in used:
                continue
            upper = (lst.get("name") or "").upper()
            if any(word in upper for word in keywords):
                result[key] = {"id": lst["id"], "name": lst["name"]}
                used.add(lst["id"])
                break
    return result


def board_info(client, board_ref: str) -> dict:
    ref = parse_board_ref(board_ref)
    board = client.get("/boards/%s" % ref, fields="id,name,url")
    board_id = board["id"]
    lists = [{"id": l["id"], "name": l["name"]}
             for l in client.get("/boards/%s/lists" % board_id, fields="id,name")]
    fields = []
    for f in client.get("/boards/%s/customFields" % board_id):
        options = {}
        for opt in f.get("options") or []:
            text = ((opt.get("value") or {}).get("text") or "").strip()
            if text:
                options[text] = opt["id"]
        fields.append({"id": f["id"], "name": f.get("name"), "type": f.get("type"), "options": options})
    members = [{"id": m["id"], "username": m.get("username"), "fullName": m.get("fullName")}
               for m in client.get("/boards/%s/members" % board_id)]
    return {
        "boardId": board_id,
        "name": board.get("name"),
        "url": board.get("url"),
        "lists": lists,
        "customFields": fields,
        "members": members,
        "guess": guess_list_mapping(lists),
    }
