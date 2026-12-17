"""Trello REST helper for ds: board info, snapshot, #idShort lookup, safe description append.

Key and token come only from TRELLO_API_KEY / TRELLO_TOKEN. They are never written to
disk, printed, or included in error messages.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from check_append import insert_lines, is_append_only
from ds_common import LIST_KEYS, ConfigError, load_config, now_iso, write_json_atomic

API = "https://api.trello.com/1"
TIMEOUT = 30
RETRY_DELAYS = (1, 2, 4)
DESC_LIMIT = 16384

DETAIL_LISTS = ("tasks", "bugs", "inProgress", "testing")
IMAGE_LISTS = ("tasks", "bugs")
CARD_FIELDS = "id,idShort,name,url,idList,desc,dateLastActivity"
IMAGE_EXT = {
    "image/png": "png", "image/jpeg": "jpg", "image/jpg": "jpg", "image/gif": "gif",
    "image/webp": "webp", "image/heic": "heic", "image/heif": "heif", "image/bmp": "bmp",
    "image/svg+xml": "svg", "image/tiff": "tiff",
}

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


def _is_trello_host(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return host == "trello.com" or host.endswith(".trello.com")


class _NoAuthOffTrello(urllib.request.HTTPRedirectHandler):
    """Redirect handler that drops the Authorization header when leaving Trello.

    The stdlib handler copies every header except Content-Length/Content-Type into the
    redirected request, so without this the key and token would follow an attachment
    download to a pre-signed S3 or CDN URL.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and not _is_trello_host(new.full_url):
            new.remove_header("Authorization")
        return new


def _default_opener():
    return urllib.request.build_opener(_NoAuthOffTrello).open


class _Retryable(Exception):
    pass


class TrelloClient:
    def __init__(self, key: str, token: str, opener=None, sleep=time.sleep):
        self._key = key
        self._token = token
        self._opener = opener or _default_opener()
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
        headers = {}
        if _is_trello_host(url):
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


def custom_field_values(card_raw: dict, fields_cfg: dict) -> dict:
    """{"priority": option text or None, "buildVersion": text or None} from customFieldItems."""
    priority_id = (fields_cfg.get("priority") or {}).get("id")
    options = (fields_cfg.get("priority") or {}).get("options") or {}
    by_option = {opt_id: text for text, opt_id in options.items()}
    build_id = (fields_cfg.get("buildVersion") or {}).get("id")
    result = {"priority": None, "buildVersion": None}
    for item in card_raw.get("customFieldItems") or []:
        field_id = item.get("idCustomField")
        if priority_id and field_id == priority_id and item.get("idValue"):
            result["priority"] = by_option.get(item["idValue"])
        elif build_id and field_id == build_id:
            value = item.get("value") or {}
            text = value.get("text")
            if text is None and value.get("number") is not None:
                text = str(value["number"])
            text = (text or "").strip()
            result["buildVersion"] = text or None
    return result


def _comment(action: dict) -> dict:
    creator = action.get("memberCreator") or {}
    return {
        "id": action.get("id"),
        "authorId": action.get("idMemberCreator") or creator.get("id"),
        "authorUsername": creator.get("username"),
        "authorName": creator.get("fullName"),
        "date": action.get("date"),
        "text": (action.get("data") or {}).get("text", ""),
    }


def _attachment(raw: dict) -> dict:
    return {
        "id": raw.get("id"),
        "name": raw.get("name"),
        "url": raw.get("url"),
        "mimeType": raw.get("mimeType"),
        "isUpload": bool(raw.get("isUpload")),
        "date": raw.get("date"),
    }


def _image_ext(attachment: dict) -> str:
    mime = (attachment.get("mimeType") or "").lower()
    if mime in IMAGE_EXT:
        return IMAGE_EXT[mime]
    suffix = Path(attachment.get("name") or "").suffix.lstrip(".").lower()
    if suffix.isalnum():
        return suffix
    sub = re.sub(r"[^a-z0-9]", "", mime.split("/")[-1])
    return sub or "img"


COMMENT_LIMIT = 100


def snapshot(client, cfg: dict, run_dir: Path, image_limit: int = 6) -> dict:
    """Read every configured list into <run_dir>/board.json and download card images."""
    run_dir = Path(run_dir)
    trello = cfg["trello"]
    fields_cfg = trello.get("fields") or {}
    lists = {key: {"id": trello["lists"][key]["id"], "name": trello["lists"][key].get("name")}
             for key in LIST_KEYS}
    cards = []
    warnings = []
    for key in LIST_KEYS:
        list_id = lists[key]["id"]
        raw_cards = client.get("/lists/%s/cards" % list_id, fields=CARD_FIELDS, customFieldItems="true")
        for raw in raw_cards:
            parsed = parse_title(raw.get("name", ""))
            values = custom_field_values(raw, fields_cfg)
            comments = []
            attachments = []
            if key in DETAIL_LISTS:
                actions = client.get("/cards/%s/actions" % raw["id"], filter="commentCard",
                                     limit=COMMENT_LIMIT)
                if len(actions) >= COMMENT_LIMIT:
                    warnings.append("#%s has %d or more comments; board.json holds only the newest %d, "
                                    "fetch the card live to read the rest"
                                    % (raw["idShort"], COMMENT_LIMIT, COMMENT_LIMIT))
                comments = [_comment(a) for a in actions]
                comments.sort(key=lambda c: c.get("date") or "", reverse=True)
                attachments = [_attachment(a) for a in client.get("/cards/%s/attachments" % raw["id"])]
            images = []
            if key in IMAGE_LISTS:
                n = 0
                for att in attachments:
                    if n >= image_limit:
                        break
                    if not att["isUpload"] or not (att.get("mimeType") or "").lower().startswith("image/"):
                        continue
                    n += 1
                    rel = "assets/%s-%d.%s" % (raw["idShort"], n, _image_ext(att))
                    try:
                        client.download(att["url"], run_dir / rel)
                    except TrelloError as exc:
                        warnings.append("#%s image %s not downloaded: %s" % (raw["idShort"], att.get("name"), exc))
                        continue
                    images.append(rel)
            cards.append({
                "id": raw["id"],
                "idShort": raw["idShort"],
                "name": raw.get("name", ""),
                "platform": parsed["platform"],
                "module": parsed["module"],
                "title": parsed["title"],
                "url": raw.get("url"),
                "listKey": key,
                "listName": lists[key]["name"],
                "desc": raw.get("desc", ""),
                "dateLastActivity": raw.get("dateLastActivity"),
                "priority": values["priority"],
                "buildVersion": values["buildVersion"],
                "comments": comments,
                "attachments": attachments,
                "images": images,
            })
    board = {
        "boardId": trello["boardId"],
        "takenAt": now_iso(),
        "lists": lists,
        "cards": cards,
        "warnings": warnings,
    }
    write_json_atomic(run_dir / "board.json", board)
    return board


def find_by_short_id(client, board_id: str, id_short: int) -> dict:
    return client.get("/boards/%s/cards/%d" % (board_id, int(id_short)))


def append_to_description(client, card_id: str, lines: list[str], heading: str | None = None,
                          new_heading: str | None = None) -> dict:
    """Append lines to a card description; never changes an existing line."""
    wanted = [ln.rstrip() for ln in lines if ln.strip()]
    if not wanted:
        return {"status": "rejected", "reason": "no lines to append"}
    current = (client.get("/cards/%s" % card_id, fields="desc") or {}).get("desc") or ""
    existing = {ln.rstrip() for ln in current.split("\n")}
    if all(ln in existing for ln in wanted):
        return {"status": "already_present", "reason": "every line is already in the description"}
    try:
        new = insert_lines(current, lines, heading=heading, new_heading=new_heading)
    except ValueError as exc:
        return {"status": "rejected", "reason": str(exc)}
    ok, reason = is_append_only(current, new)
    if not ok:
        return {"status": "rejected", "reason": reason}
    if len(new) > DESC_LIMIT:
        return {"status": "rejected",
                "reason": "description would exceed Trello's %d character limit" % DESC_LIMIT}
    client.put("/cards/%s" % card_id, desc=new)
    return {"status": "ok", "reason": ""}


def _print_json(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None, client_factory=None) -> int:
    parser = argparse.ArgumentParser(description="Trello REST helper for the ds plugin.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("board-info", help="print board lists, custom fields, members and a list guess")
    p.add_argument("--board", required=True, help="board URL, short link or id")
    p = sub.add_parser("snapshot", help="write <run>/board.json and download card images")
    p.add_argument("--workspace", required=True)
    p.add_argument("--run", required=True)
    p.add_argument("--image-limit", type=int, default=6)
    p = sub.add_parser("lookup", help="print the raw card with this #idShort")
    p.add_argument("--workspace", required=True)
    p.add_argument("--short", required=True, type=int)
    p = sub.add_parser("append", help="append lines to a card description, append-only")
    p.add_argument("--workspace", required=True)
    p.add_argument("--card", required=True)
    p.add_argument("--lines-file", required=True)
    p.add_argument("--heading")
    p.add_argument("--new-heading")
    args = parser.parse_args(argv)

    factory = client_factory or TrelloClient.from_env
    try:
        if args.command == "board-info":
            _print_json(board_info(factory(), args.board))
            return 0
        cfg = load_config(args.workspace)
        client = factory()
        if args.command == "snapshot":
            try:
                board = snapshot(client, cfg, Path(args.run), image_limit=args.image_limit)
            except OSError as exc:
                print("error: cannot write under %s: %s" % (args.run, exc), file=sys.stderr)
                return 1
            _print_json({"cards": len(board["cards"]),
                         "images": sum(len(c["images"]) for c in board["cards"]),
                         "warnings": board["warnings"]})
            return 0
        if args.command == "lookup":
            _print_json(find_by_short_id(client, cfg["trello"]["boardId"], args.short))
            return 0
        try:
            lines = Path(args.lines_file).read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError) as exc:
            print("error: cannot read lines file %s: %s" % (args.lines_file, exc), file=sys.stderr)
            return 1
        result = append_to_description(client, args.card, lines,
                                       heading=args.heading, new_heading=args.new_heading)
        _print_json(result)
        return 0 if result["status"] in ("ok", "already_present") else 2
    except (TrelloError, ConfigError, OSError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
