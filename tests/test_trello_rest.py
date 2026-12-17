from __future__ import annotations


import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import io
import json
import os
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import trello_rest
from trello_rest import (API, TrelloClient, TrelloError, append_to_description, board_info,
                         custom_field_values, find_by_short_id, guess_list_mapping,
                         parse_board_ref, parse_title, snapshot)

KEY = "k3y0123456789abcdef"
TOKEN = "t0ken0123456789abcdefSECRET"


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200):
        self._body = body
        self.status = status

    def read(self):
        return self._body

    def close(self):
        pass


class FakeOpener:
    """Records every request; answers from canned responses keyed by (method, url path).

    A route holds a list of responses used in order; the last one repeats.
    A response is an int (HTTP error status), bytes (raw body), or any JSON value.
    Unknown routes answer HTTP 404.
    """

    def __init__(self):
        self.routes = {}
        self.requests = []

    def add(self, method, path, *responses):
        self.routes[(method, path)] = list(responses)
        return self

    def calls(self, method=None, path=None):
        return [r for r in self.requests
                if (method is None or r["method"] == method) and (path is None or r["path"] == path)]

    def __call__(self, request, timeout=None):
        parts = urllib.parse.urlsplit(request.full_url)
        self.requests.append({
            "method": request.get_method(),
            "url": request.full_url,
            "path": parts.path,
            "query": dict(urllib.parse.parse_qsl(parts.query)),
            "body": request.data,
            "form": dict(urllib.parse.parse_qsl(request.data.decode("utf-8"))) if request.data else {},
            "headers": {k.lower(): v for k, v in request.header_items()},
            "timeout": timeout,
        })
        queue = self.routes.get((request.get_method(), parts.path))
        if not queue:
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, io.BytesIO(b"not found"))
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, int):
            raise urllib.error.HTTPError(request.full_url, item, "error", {},
                                         io.BytesIO(("error for key " + KEY).encode("utf-8")))
        if isinstance(item, bytes):
            return FakeResponse(item)
        return FakeResponse(json.dumps(item).encode("utf-8"))


def make_client(opener, sleeps=None):
    sleeps = [] if sleeps is None else sleeps
    return TrelloClient(KEY, TOKEN, opener=opener, sleep=sleeps.append)


class ClientTests(unittest.TestCase):
    def test_get_sends_key_token_and_params_as_query(self):
        op = FakeOpener().add("GET", "/1/boards/B1", {"id": "B1"})
        result = make_client(op).get("/boards/B1", fields="id,name,url", customFieldItems=True)
        self.assertEqual(result, {"id": "B1"})
        req = op.requests[0]
        self.assertTrue(req["url"].startswith(API + "/boards/B1?"))
        self.assertEqual(req["query"], {"fields": "id,name,url", "customFieldItems": "true",
                                        "key": KEY, "token": TOKEN})
        self.assertIsNone(req["body"])
        self.assertEqual(req["timeout"], trello_rest.TIMEOUT)

    def test_put_sends_form_body(self):
        op = FakeOpener().add("PUT", "/1/cards/C1", {"id": "C1"})
        make_client(op).put("/cards/C1", desc="line 1\nline 2 🟢")
        req = op.requests[0]
        self.assertEqual(req["method"], "PUT")
        self.assertEqual(req["form"], {"desc": "line 1\nline 2 🟢"})
        self.assertEqual(req["headers"]["content-type"], "application/x-www-form-urlencoded")
        self.assertEqual(req["query"], {"key": KEY, "token": TOKEN})

    def test_download_uses_oauth_header_and_writes_file(self):
        url = "https://trello.com/1/cards/C1/attachments/A1/download/shot.png"
        op = FakeOpener().add("GET", "/1/cards/C1/attachments/A1/download/shot.png", b"\x89PNGdata")
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "assets" / "512-1.png"
            out = make_client(op).download(url, dest)
            self.assertEqual(out, dest)
            self.assertEqual(dest.read_bytes(), b"\x89PNGdata")
            self.assertFalse((Path(tmp) / "assets" / "512-1.png.part").exists())
        req = op.requests[0]
        self.assertEqual(req["headers"]["authorization"],
                         'OAuth oauth_consumer_key="%s", oauth_token="%s"' % (KEY, TOKEN))
        self.assertNotIn("key", req["query"])
        self.assertNotIn("token", req["query"])

    def test_download_never_sends_credentials_to_other_hosts(self):
        op = FakeOpener().add("GET", "/bucket/shot.png", b"img")
        with tempfile.TemporaryDirectory() as tmp:
            make_client(op).download("https://example-cdn.test/bucket/shot.png", Path(tmp) / "a.png")
        self.assertNotIn("authorization", op.requests[0]["headers"])

    def _redirect(self, newurl):
        handler = trello_rest._NoAuthOffTrello()
        req = urllib.request.Request(
            "https://trello.com/1/cards/C1/attachments/A1/download/shot.png", method="GET",
            headers={"Authorization": 'OAuth oauth_consumer_key="%s", oauth_token="%s"' % (KEY, TOKEN)})
        return handler.redirect_request(req, None, 302, "Found", {}, newurl)

    def test_redirect_off_trello_drops_authorization(self):
        new = self._redirect("https://s3.amazonaws.com/trello-attachments/shot.png?X-Amz-Signature=x")
        self.assertIsNotNone(new)
        self.assertIsNone(new.get_header("Authorization"))
        self.assertFalse(new.has_header("Authorization"))
        self.assertNotIn(KEY, repr(new.header_items()))
        self.assertNotIn(TOKEN, repr(new.header_items()))

    def test_redirect_within_trello_keeps_authorization(self):
        new = self._redirect("https://api.trello.com/1/cards/C1/attachments/A1/download/shot.png")
        self.assertEqual(new.get_header("Authorization"),
                         'OAuth oauth_consumer_key="%s", oauth_token="%s"' % (KEY, TOKEN))

    def test_redirect_to_lookalike_host_drops_authorization(self):
        new = self._redirect("https://trello.com.evil.test/shot.png")
        self.assertFalse(new.has_header("Authorization"))

    def test_default_opener_uses_no_auth_redirect_handler(self):
        client = TrelloClient(KEY, TOKEN)
        director = getattr(client._opener, "__self__", None)
        self.assertIsInstance(director, urllib.request.OpenerDirector)
        self.assertTrue(any(isinstance(h, trello_rest._NoAuthOffTrello) for h in director.handlers))
        self.assertFalse(any(type(h) is urllib.request.HTTPRedirectHandler for h in director.handlers))

    def test_retry_on_429_then_success(self):
        sleeps = []
        op = FakeOpener().add("GET", "/1/boards/B1", 429, 503, {"id": "B1"})
        self.assertEqual(make_client(op, sleeps).get("/boards/B1"), {"id": "B1"})
        self.assertEqual(sleeps, [1, 2])
        self.assertEqual(len(op.requests), 3)

    def test_raises_after_three_retries(self):
        sleeps = []
        op = FakeOpener().add("GET", "/1/boards/B1", 429)
        with self.assertRaises(TrelloError) as ctx:
            make_client(op, sleeps).get("/boards/B1")
        self.assertEqual(sleeps, [1, 2, 4])
        self.assertEqual(len(op.requests), 4)
        self.assertIn("GET /boards/B1", str(ctx.exception))

    def test_put_and_download_also_retry(self):
        sleeps = []
        op = FakeOpener().add("PUT", "/1/cards/C1", 500, {"id": "C1"})
        make_client(op, sleeps).put("/cards/C1", desc="x")
        self.assertEqual(sleeps, [1])
        op2 = FakeOpener().add("GET", "/1/cards/C1/attachments/A1/download/a.png", 502, b"img")
        with tempfile.TemporaryDirectory() as tmp:
            make_client(op2, sleeps).download(
                "https://trello.com/1/cards/C1/attachments/A1/download/a.png", Path(tmp) / "a.png")
        self.assertEqual(sleeps, [1, 1])

    def test_4xx_is_not_retried(self):
        sleeps = []
        op = FakeOpener().add("GET", "/1/boards/B1", 401)
        with self.assertRaises(TrelloError):
            make_client(op, sleeps).get("/boards/B1")
        self.assertEqual(sleeps, [])
        self.assertEqual(len(op.requests), 1)

    def test_error_text_never_contains_key_or_token(self):
        for status in (401, 404, 429, 500):
            op = FakeOpener().add("GET", "/1/boards/B1", status)
            with self.assertRaises(TrelloError) as ctx:
                make_client(op).get("/boards/B1")
            text = str(ctx.exception)
            self.assertNotIn(KEY, text)
            self.assertNotIn(TOKEN, text)

    def test_network_error_text_is_redacted(self):
        def opener(request, timeout=None):
            raise urllib.error.URLError("refused for " + request.full_url)
        client = TrelloClient(KEY, TOKEN, opener=opener, sleep=lambda s: None)
        with self.assertRaises(TrelloError) as ctx:
            client.get("/boards/B1")
        self.assertNotIn(KEY, str(ctx.exception))
        self.assertNotIn(TOKEN, str(ctx.exception))

    def test_from_env(self):
        with mock.patch.dict(os.environ, {"TRELLO_API_KEY": KEY, "TRELLO_TOKEN": TOKEN}):
            self.assertIsInstance(TrelloClient.from_env(), TrelloClient)
        with mock.patch.dict(os.environ, {"TRELLO_API_KEY": "", "TRELLO_TOKEN": ""}):
            with self.assertRaises(TrelloError) as ctx:
                TrelloClient.from_env()
        self.assertIn("TRELLO_API_KEY", str(ctx.exception))


class ParseTests(unittest.TestCase):
    def test_parse_board_ref(self):
        self.assertEqual(parse_board_ref("https://trello.com/b/AbC123/salon-v1"), "AbC123")
        self.assertEqual(parse_board_ref("https://trello.com/b/AbC123"), "AbC123")
        self.assertEqual(parse_board_ref("  5f1a2b3c4d5e6f7a8b9c0d1e "), "5f1a2b3c4d5e6f7a8b9c0d1e")
        self.assertEqual(parse_board_ref("AbC123"), "AbC123")

    def test_parse_title(self):
        self.assertEqual(parse_title("[Windows POS • Appointments] UI Opt"),
                         {"platform": "Windows POS", "module": "Appointments", "title": "UI Opt"})
        self.assertEqual(parse_title("[V1 • Build Plan] Windows 1.9.3 target"),
                         {"platform": "V1", "module": "Build Plan", "title": "Windows 1.9.3 target"})
        self.assertEqual(parse_title("[Appointments] X"),
                         {"platform": None, "module": "Appointments", "title": "X"})
        self.assertEqual(parse_title("Plain card name"),
                         {"platform": None, "module": None, "title": "Plain card name"})


REAL_LISTS = [
    {"id": "L1", "name": "TASKS"},
    {"id": "L2", "name": "BUGS AND PRIORITY"},
    {"id": "L3", "name": "JIRA IN PROGRESS"},
    {"id": "L4", "name": "TESTING & COMPLETE"},
    {"id": "L5", "name": "BUILD RELEASE"},
    {"id": "L6", "name": "NOTES"},
]


class GuessTests(unittest.TestCase):
    def test_real_board_list_names(self):
        self.assertEqual(guess_list_mapping(REAL_LISTS), {
            "tasks": {"id": "L1", "name": "TASKS"},
            "bugs": {"id": "L2", "name": "BUGS AND PRIORITY"},
            "inProgress": {"id": "L3", "name": "JIRA IN PROGRESS"},
            "testing": {"id": "L4", "name": "TESTING & COMPLETE"},
            "release": {"id": "L5", "name": "BUILD RELEASE"},
            "notes": {"id": "L6", "name": "NOTES"},
        })

    def test_order_on_board_does_not_matter(self):
        guess = guess_list_mapping(list(reversed(REAL_LISTS)))
        self.assertEqual(guess["testing"]["id"], "L4")
        self.assertEqual(guess["tasks"]["id"], "L1")
        self.assertEqual(guess["inProgress"]["id"], "L3")

    def test_case_insensitive_and_missing_keys(self):
        guess = guess_list_mapping([{"id": "a", "name": "Tasks"}, {"id": "b", "name": "Bug reports"}])
        self.assertEqual(guess["tasks"], {"id": "a", "name": "Tasks"})
        self.assertEqual(guess["bugs"], {"id": "b", "name": "Bug reports"})
        for key in ("inProgress", "testing", "release", "notes"):
            self.assertIsNone(guess[key])

    def test_one_list_never_maps_to_two_keys(self):
        guess = guess_list_mapping([{"id": "x", "name": "TASK TESTING NOTES"}])
        ids = [v["id"] for v in guess.values() if v]
        self.assertEqual(ids, ["x"])
        self.assertEqual(guess["testing"]["id"], "x")


def board_fixture_opener():
    op = FakeOpener()
    op.add("GET", "/1/boards/AbC123", {"id": "B1", "name": "SALON V1", "url": "https://trello.com/b/AbC123/salon-v1"})
    op.add("GET", "/1/boards/B1/lists", REAL_LISTS)
    op.add("GET", "/1/boards/B1/customFields", [
        {"id": "F1", "name": "Priority", "type": "list", "options": [
            {"id": "O1", "value": {"text": "This Week"}},
            {"id": "O2", "value": {"text": "Next Week"}},
            {"id": "O3", "value": {"text": "This Month"}},
            {"id": "O4", "value": {"text": "Next Month"}},
        ]},
        {"id": "F2", "name": "Build Version", "type": "text"},
    ])
    op.add("GET", "/1/boards/B1/members", [
        {"id": "M1", "username": "danh123", "fullName": "Danh"},
        {"id": "M2", "username": "kai", "fullName": "Kai"},
    ])
    return op


class BoardInfoTests(unittest.TestCase):
    def test_board_info(self):
        op = board_fixture_opener()
        info = board_info(make_client(op), "https://trello.com/b/AbC123/salon-v1")
        self.assertEqual(info["boardId"], "B1")
        self.assertEqual(info["name"], "SALON V1")
        self.assertEqual(info["url"], "https://trello.com/b/AbC123/salon-v1")
        self.assertEqual(info["lists"], REAL_LISTS)
        self.assertEqual(info["customFields"], [
            {"id": "F1", "name": "Priority", "type": "list",
             "options": {"This Week": "O1", "Next Week": "O2", "This Month": "O3", "Next Month": "O4"}},
            {"id": "F2", "name": "Build Version", "type": "text", "options": {}},
        ])
        self.assertEqual(info["members"], [
            {"id": "M1", "username": "danh123", "fullName": "Danh"},
            {"id": "M2", "username": "kai", "fullName": "Kai"},
        ])
        self.assertEqual(info["guess"]["testing"], {"id": "L4", "name": "TESTING & COMPLETE"})
        self.assertEqual(info["guess"]["inProgress"], {"id": "L3", "name": "JIRA IN PROGRESS"})
        self.assertEqual(op.calls("GET", "/1/boards/AbC123")[0]["query"]["fields"], "id,name,url")
        self.assertEqual(op.calls("GET", "/1/boards/B1/lists")[0]["query"]["fields"], "id,name")


# ---------------------------------------------------------------------------
# Part 2: custom fields, snapshot, lookup, safe append, CLI
# ---------------------------------------------------------------------------

FIELDS_CFG = {
    "priority": {"id": "F1", "options": {"This Week": "O1", "Next Week": "O2",
                                         "This Month": "O3", "Next Month": "O4"}},
    "buildVersion": {"id": "F2"},
}

LIST_IDS = {"tasks": "L1", "bugs": "L2", "inProgress": "L3", "testing": "L4", "release": "L5", "notes": "L6"}
LIST_NAMES = {"tasks": "TASKS", "bugs": "BUGS AND PRIORITY", "inProgress": "JIRA IN PROGRESS",
              "testing": "TESTING & COMPLETE", "release": "BUILD RELEASE", "notes": "NOTES"}


def make_cfg():
    return {
        "version": 1,
        "workspace": None,
        "repos": {"mobile": None, "fe": None, "be": None, "pencil": None, "docs": "/tmp/docs-not-used"},
        "productOwner": {"name": "Danh", "trelloMemberId": "M1", "trelloUsername": "danh123"},
        "trello": {
            "boardId": "B1",
            "boardUrl": "https://trello.com/b/AbC123/salon-v1",
            "lists": {k: {"id": LIST_IDS[k], "name": LIST_NAMES[k]} for k in LIST_IDS},
            "fields": FIELDS_CFG,
        },
        "jira": {"mcpPrefix": "mcp__claude_ai_Atlassian_MCP__", "cloudId": "c1", "projectKey": "SBV3",
                 "issueTypes": {"bug": "1", "task": "2"},
                 "buildVersionField": {"kind": "fixVersions", "id": "fixVersions"}, "labels": ["ds"]},
        "priorityMap": {
            "This Week": {"jira": "Highest", "release": "🔴"},
            "Next Week": {"jira": "High", "release": "🟠"},
            "This Month": {"jira": "Medium", "release": "🟢"},
            "Next Month": {"jira": "Low", "release": "🟢"},
        },
        "pencil": {"designFile": None},
        "verified": {"trello": True, "jira": True, "pencil": False, "at": "2026-12-16T10:00:00Z"},
    }


DANH = {"id": "M1", "username": "danh123", "fullName": "Danh"}
KAI = {"id": "M2", "username": "kai", "fullName": "Kai"}


def comment_action(action_id, member, date, text):
    return {"id": action_id, "idMemberCreator": member["id"], "type": "commentCard", "date": date,
            "data": {"text": text}, "memberCreator": member}


def snapshot_opener():
    op = FakeOpener()
    op.add("GET", "/1/lists/L1/cards", [
        {"id": "c512", "idShort": 512, "name": "[Windows POS • Appointments] UI Opt",
         "url": "https://trello.com/c/aB12/512-ui-opt", "idList": "L1", "desc": "Grid is slow",
         "dateLastActivity": "2026-12-15T09:00:00.000Z",
         "customFieldItems": [
             {"id": "i1", "idCustomField": "F1", "idValue": "O1"},
             {"id": "i2", "idCustomField": "F2", "value": {"text": "1.9.3"}},
         ]},
        {"id": "c513", "idShort": 513, "name": "Plain task", "url": "https://trello.com/c/cD34/513",
         "idList": "L1", "desc": "", "dateLastActivity": "2026-12-14T09:00:00.000Z", "customFieldItems": []},
    ])
    op.add("GET", "/1/lists/L2/cards", [
        {"id": "c544", "idShort": 544, "name": "[iOS • Checkout] Crash on tip", "url": "https://trello.com/c/eF56/544",
         "idList": "L2", "desc": "Crashes", "dateLastActivity": "2026-12-15T10:00:00.000Z",
         "customFieldItems": [{"id": "i3", "idCustomField": "F1", "idValue": "O2"}]},
    ])
    op.add("GET", "/1/lists/L3/cards", [])
    op.add("GET", "/1/lists/L4/cards", [])
    op.add("GET", "/1/lists/L5/cards", [
        {"id": "c600", "idShort": 600, "name": "[V1 • Build Plan] Windows 1.9.3 target",
         "url": "https://trello.com/c/gH78/600", "idList": "L5", "desc": "## What's in 1.9.3",
         "dateLastActivity": "2026-12-10T10:00:00.000Z", "customFieldItems": []},
    ])
    op.add("GET", "/1/lists/L6/cards", [])
    op.add("GET", "/1/cards/c512/actions", [
        comment_action("a1", KAI, "2026-12-10T08:00:00.000Z", "older comment"),
        comment_action("a2", DANH, "2026-12-12T08:00:00.000Z", "Looks good, go ahead"),
    ])
    op.add("GET", "/1/cards/c512/attachments", [
        {"id": "t1", "name": "grid.png", "url": "https://trello.com/1/cards/c512/attachments/t1/download/grid.png",
         "mimeType": "image/png", "isUpload": True, "date": "2026-12-01T00:00:00.000Z", "bytes": 10},
        {"id": "t2", "name": "spec.pdf", "url": "https://trello.com/1/cards/c512/attachments/t2/download/spec.pdf",
         "mimeType": "application/pdf", "isUpload": True, "date": "2026-12-01T00:00:00.000Z"},
        {"id": "t3", "name": "photo.jpeg", "url": "https://trello.com/1/cards/c512/attachments/t3/download/photo.jpeg",
         "mimeType": "image/jpeg", "isUpload": True, "date": "2026-12-02T00:00:00.000Z"},
    ])
    op.add("GET", "/1/cards/c513/actions", [])
    op.add("GET", "/1/cards/c513/attachments", [])
    op.add("GET", "/1/cards/c544/actions", [
        comment_action("a3", KAI, "2026-12-15T11:00:00.000Z", "🔍 Being checked: 2026-12-15. Summary to follow."),
    ])
    op.add("GET", "/1/cards/c544/attachments", [
        {"id": "t4", "name": "Figma link", "url": "https://www.figma.com/file/x", "mimeType": "",
         "isUpload": False, "date": "2026-12-03T00:00:00.000Z"},
    ])
    op.add("GET", "/1/cards/c512/attachments/t1/download/grid.png", b"PNGDATA")
    op.add("GET", "/1/cards/c512/attachments/t3/download/photo.jpeg", b"JPEGDATA")
    return op


class CustomFieldValueTests(unittest.TestCase):
    def test_priority_and_build_version(self):
        raw = {"customFieldItems": [
            {"idCustomField": "F1", "idValue": "O3"},
            {"idCustomField": "F2", "value": {"text": " 1.9.4 "}},
            {"idCustomField": "OTHER", "value": {"text": "ignored"}},
        ]}
        self.assertEqual(custom_field_values(raw, FIELDS_CFG), {"priority": "This Month", "buildVersion": "1.9.4"})

    def test_missing_and_unknown_values(self):
        self.assertEqual(custom_field_values({}, FIELDS_CFG), {"priority": None, "buildVersion": None})
        raw = {"customFieldItems": [{"idCustomField": "F1", "idValue": "GONE"},
                                    {"idCustomField": "F2", "value": {"text": ""}}]}
        self.assertEqual(custom_field_values(raw, FIELDS_CFG), {"priority": None, "buildVersion": None})


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self.tmp.name) / "runs" / "2026-12-16-1430"
        self.run_dir.mkdir(parents=True)
        self.op = snapshot_opener()
        self.board = snapshot(make_client(self.op), make_cfg(), self.run_dir)
        self.cards = {c["idShort"]: c for c in self.board["cards"]}

    def tearDown(self):
        self.tmp.cleanup()

    def test_board_json_written_and_returned(self):
        on_disk = json.loads((self.run_dir / "board.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk, self.board)
        self.assertEqual(self.board["boardId"], "B1")
        self.assertRegex(self.board["takenAt"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(self.board["lists"]["testing"], {"id": "L4", "name": "TESTING & COMPLETE"})
        self.assertEqual(sorted(self.cards), [512, 513, 544, 600])
        self.assertEqual(self.board["warnings"], [])

    def test_list_requests_use_card_fields_and_custom_fields(self):
        for list_id in LIST_IDS.values():
            req = self.op.calls("GET", "/1/lists/%s/cards" % list_id)[0]
            self.assertEqual(req["query"]["fields"], "id,idShort,name,url,idList,desc,dateLastActivity")
            self.assertEqual(req["query"]["customFieldItems"], "true")

    def test_card_fields(self):
        c = self.cards[512]
        self.assertEqual(c["id"], "c512")
        self.assertEqual(c["name"], "[Windows POS • Appointments] UI Opt")
        self.assertEqual((c["platform"], c["module"], c["title"]), ("Windows POS", "Appointments", "UI Opt"))
        self.assertEqual((c["listKey"], c["listName"]), ("tasks", "TASKS"))
        self.assertEqual((c["priority"], c["buildVersion"]), ("This Week", "1.9.3"))
        self.assertEqual(c["url"], "https://trello.com/c/aB12/512-ui-opt")
        self.assertEqual(c["desc"], "Grid is slow")
        self.assertEqual(c["dateLastActivity"], "2026-12-15T09:00:00.000Z")
        self.assertEqual(self.cards[513]["title"], "Plain task")
        self.assertIsNone(self.cards[513]["module"])
        self.assertEqual((self.cards[544]["listKey"], self.cards[544]["priority"]), ("bugs", "Next Week"))

    def test_comments_newest_first_with_author(self):
        self.assertEqual(self.cards[512]["comments"], [
            {"id": "a2", "authorId": "M1", "authorUsername": "danh123", "authorName": "Danh",
             "date": "2026-12-12T08:00:00.000Z", "text": "Looks good, go ahead"},
            {"id": "a1", "authorId": "M2", "authorUsername": "kai", "authorName": "Kai",
             "date": "2026-12-10T08:00:00.000Z", "text": "older comment"},
        ])
        req = self.op.calls("GET", "/1/cards/c512/actions")[0]
        self.assertEqual(req["query"]["filter"], "commentCard")
        self.assertEqual(req["query"]["limit"], "100")

    def test_attachments_metadata(self):
        atts = self.cards[512]["attachments"]
        self.assertEqual([a["id"] for a in atts], ["t1", "t2", "t3"])
        self.assertEqual(atts[1], {"id": "t2", "name": "spec.pdf",
                                   "url": "https://trello.com/1/cards/c512/attachments/t2/download/spec.pdf",
                                   "mimeType": "application/pdf", "isUpload": True,
                                   "date": "2026-12-01T00:00:00.000Z"})

    def test_images_downloaded_for_uploaded_images_on_tasks_and_bugs_only(self):
        self.assertEqual(self.cards[512]["images"], ["assets/512-1.png", "assets/512-2.jpg"])
        self.assertEqual((self.run_dir / "assets" / "512-1.png").read_bytes(), b"PNGDATA")
        self.assertEqual((self.run_dir / "assets" / "512-2.jpg").read_bytes(), b"JPEGDATA")
        self.assertEqual(sorted(p.name for p in (self.run_dir / "assets").iterdir()), ["512-1.png", "512-2.jpg"])
        self.assertEqual(self.cards[544]["images"], [])
        self.assertEqual(self.op.calls("GET", "/1/cards/c512/attachments/t2/download/spec.pdf"), [])
        dl = self.op.calls("GET", "/1/cards/c512/attachments/t1/download/grid.png")[0]
        self.assertTrue(dl["headers"]["authorization"].startswith("OAuth oauth_consumer_key="))

    def test_release_card_has_no_comments_or_attachments_and_no_calls(self):
        c = self.cards[600]
        self.assertEqual((c["listKey"], c["comments"], c["attachments"], c["images"]), ("release", [], [], []))
        self.assertEqual((c["platform"], c["module"]), ("V1", "Build Plan"))
        self.assertEqual(self.op.calls("GET", "/1/cards/c600/actions"), [])
        self.assertEqual(self.op.calls("GET", "/1/cards/c600/attachments"), [])

    def test_image_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            board = snapshot(make_client(snapshot_opener()), make_cfg(), Path(tmp), image_limit=1)
            card = [c for c in board["cards"] if c["idShort"] == 512][0]
            self.assertEqual(card["images"], ["assets/512-1.png"])
            self.assertFalse((Path(tmp) / "assets" / "512-2.jpg").exists())

    def test_failed_image_download_is_a_warning_not_a_crash(self):
        op = snapshot_opener()
        op.add("GET", "/1/cards/c512/attachments/t3/download/photo.jpeg", 404)
        with tempfile.TemporaryDirectory() as tmp:
            board = snapshot(make_client(op), make_cfg(), Path(tmp))
        card = [c for c in board["cards"] if c["idShort"] == 512][0]
        self.assertEqual(card["images"], ["assets/512-1.png"])
        self.assertEqual(len(board["warnings"]), 1)
        self.assertIn("#512", board["warnings"][0])
        self.assertNotIn(TOKEN, board["warnings"][0])


    def test_hundred_comments_adds_a_warning_naming_the_card(self):
        op = snapshot_opener()
        full = [{"id": "a%d" % i, "date": "2026-12-%02dT10:00:00.000Z" % (1 + i % 28),
                 "memberCreator": {"fullName": "Kai"}, "data": {"text": "c%d" % i}} for i in range(100)]
        op.add("GET", "/1/cards/c544/actions", full)
        with tempfile.TemporaryDirectory() as tmp:
            board = snapshot(make_client(op), make_cfg(), Path(tmp))
            on_disk = json.loads((Path(tmp) / "board.json").read_text(encoding="utf-8"))
        self.assertEqual(len(board["warnings"]), 1)
        self.assertIn("#544", board["warnings"][0])
        self.assertIn("live", board["warnings"][0])
        self.assertEqual(on_disk["warnings"], board["warnings"])

    def test_fewer_than_hundred_comments_no_warning(self):
        self.assertEqual(self.board["warnings"], [])


class LookupTests(unittest.TestCase):
    def test_find_by_short_id(self):
        op = FakeOpener().add("GET", "/1/boards/B1/cards/512", {"id": "c512", "idShort": 512})
        self.assertEqual(find_by_short_id(make_client(op), "B1", 512), {"id": "c512", "idShort": 512})


PLAN_DESC = ("## What's in 1.9.3\n\n**Tickets**\n- 🟢 [#520 Ticket printing](https://trello.com/c/m) · ok\n\n"
             "## Not in 1.9.3\n- [#530 Loyalty] later\n")
NEW_LINE = "- 🟢 [#531 Reprint last ticket](https://trello.com/c/q) · Testing & Complete · SBV3-784 Tested · ok"


class AppendTests(unittest.TestCase):
    def opener(self, desc):
        return (FakeOpener()
                .add("GET", "/1/cards/P1", {"id": "P1", "desc": desc})
                .add("PUT", "/1/cards/P1", {"id": "P1"}))

    def test_ok_writes_new_description(self):
        op = self.opener(PLAN_DESC)
        result = append_to_description(make_client(op), "P1", [NEW_LINE], heading="Tickets")
        self.assertEqual(result, {"status": "ok", "reason": ""})
        self.assertEqual(op.calls("GET", "/1/cards/P1")[0]["query"]["fields"], "desc")
        puts = op.calls("PUT", "/1/cards/P1")
        self.assertEqual(len(puts), 1)
        new_desc = puts[0]["form"]["desc"]
        self.assertIn("· ok\n" + NEW_LINE + "\n\n## Not in 1.9.3", new_desc)
        self.assertEqual(trello_rest.is_append_only(PLAN_DESC, new_desc), (True, ""))

    def test_ok_with_new_heading(self):
        op = self.opener(PLAN_DESC)
        result = append_to_description(make_client(op), "P1", [NEW_LINE], heading="Reports", new_heading="Reports")
        self.assertEqual(result["status"], "ok")
        new_desc = op.calls("PUT", "/1/cards/P1")[0]["form"]["desc"]
        self.assertLess(new_desc.index("### Reports"), new_desc.index("## Not in 1.9.3"))

    def test_already_present_sends_no_put(self):
        op = self.opener(PLAN_DESC.replace("· ok\n", "· ok\n" + NEW_LINE + "\n", 1))
        result = append_to_description(make_client(op), "P1", [NEW_LINE], heading="Tickets")
        self.assertEqual(result["status"], "already_present")
        self.assertEqual(op.calls("PUT"), [])

    def test_rejected_when_heading_missing_sends_no_put(self):
        op = self.opener(PLAN_DESC)
        result = append_to_description(make_client(op), "P1", [NEW_LINE], heading="Nope")
        self.assertEqual(result["status"], "rejected")
        self.assertIn("Nope", result["reason"])
        self.assertEqual(op.calls("PUT"), [])

    def test_rejected_when_not_append_only_sends_no_put(self):
        op = self.opener(PLAN_DESC)
        with mock.patch.object(trello_rest, "insert_lines", return_value="## What's in 1.9.3\n" + NEW_LINE):
            result = append_to_description(make_client(op), "P1", [NEW_LINE], heading="Tickets")
        self.assertEqual(result["status"], "rejected")
        self.assertTrue(result["reason"].startswith("missing line: "))
        self.assertEqual(op.calls("PUT"), [])

    def test_rejected_when_no_lines(self):
        op = self.opener(PLAN_DESC)
        result = append_to_description(make_client(op), "P1", ["", "  "], heading="Tickets")
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(op.calls("PUT"), [])

    def test_rejected_when_over_trello_limit(self):
        op = self.opener("## Tickets\n" + "x" * 16380)
        result = append_to_description(make_client(op), "P1", [NEW_LINE], heading="Tickets")
        self.assertEqual(result["status"], "rejected")
        self.assertIn("16384", result["reason"])
        self.assertEqual(op.calls("PUT"), [])

    def test_reads_fresh_description_every_call(self):
        op = self.opener(PLAN_DESC)
        client = make_client(op)
        append_to_description(client, "P1", [NEW_LINE], heading="Tickets")
        append_to_description(client, "P1", [NEW_LINE], heading="Tickets")
        self.assertEqual(len(op.calls("GET", "/1/cards/P1")), 2)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name) / "ws"
        cfg = make_cfg()
        cfg["workspace"] = str(self.ws)
        trello_rest.write_json_atomic(self.ws / ".ds" / "config.json", cfg)

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, argv, opener):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = trello_rest.main(argv, client_factory=lambda: make_client(opener))
        return code, out.getvalue(), err.getvalue()

    def test_board_info(self):
        code, out, _ = self.run_main(["board-info", "--board", "https://trello.com/b/AbC123/x"],
                                     board_fixture_opener())
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["boardId"], "B1")

    def test_snapshot(self):
        run_dir = self.ws / "runs" / "r1"
        code, out, _ = self.run_main(["snapshot", "--workspace", str(self.ws), "--run", str(run_dir)],
                                     snapshot_opener())
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"cards": 4, "images": 2, "warnings": []})
        self.assertTrue((run_dir / "board.json").exists())

    def test_lookup(self):
        op = FakeOpener().add("GET", "/1/boards/B1/cards/544", {"id": "c544", "idShort": 544})
        code, out, _ = self.run_main(["lookup", "--workspace", str(self.ws), "--short", "544"], op)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"id": "c544", "idShort": 544})

    def _lines_file(self, text):
        path = Path(self.tmp.name) / "lines.txt"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def test_append_exit_codes(self):
        lines = self._lines_file(NEW_LINE + "\n")
        base = ["append", "--workspace", str(self.ws), "--card", "P1", "--lines-file", lines]

        op = FakeOpener().add("GET", "/1/cards/P1", {"desc": PLAN_DESC}).add("PUT", "/1/cards/P1", {})
        code, out, _ = self.run_main(base + ["--heading", "Tickets"], op)
        self.assertEqual((code, json.loads(out)["status"]), (0, "ok"))

        op = FakeOpener().add("GET", "/1/cards/P1", {"desc": PLAN_DESC + NEW_LINE})
        code, out, _ = self.run_main(base + ["--heading", "Tickets"], op)
        self.assertEqual((code, json.loads(out)["status"]), (0, "already_present"))

        op = FakeOpener().add("GET", "/1/cards/P1", {"desc": PLAN_DESC})
        code, out, _ = self.run_main(base + ["--heading", "Nope"], op)
        self.assertEqual((code, json.loads(out)["status"]), (2, "rejected"))
        self.assertEqual(op.calls("PUT"), [])

        op = FakeOpener().add("GET", "/1/cards/P1", {"desc": PLAN_DESC}).add("PUT", "/1/cards/P1", {})
        code, out, _ = self.run_main(base + ["--heading", "Nope", "--new-heading", "Reports"], op)
        self.assertEqual((code, json.loads(out)["status"]), (0, "ok"))

    def test_missing_lines_file_error_names_the_path(self):
        missing = str(Path(self.tmp.name) / "nope-lines.txt")
        code, _, err = self.run_main(["append", "--workspace", str(self.ws), "--card", "P1",
                                      "--lines-file", missing, "--heading", "Tickets"], FakeOpener())
        self.assertEqual(code, 1)
        self.assertIn(missing, err)
        self.assertIn("cannot read lines file", err)

    def test_snapshot_write_error_names_the_run_path(self):
        blocker = Path(self.tmp.name) / "afile"
        blocker.write_text("x", encoding="utf-8")
        run_dir = blocker / "run"
        code, _, err = self.run_main(["snapshot", "--workspace", str(self.ws), "--run", str(run_dir)],
                                     snapshot_opener())
        self.assertEqual(code, 1)
        self.assertIn(str(run_dir), err)

    def test_missing_config_exits_1(self):
        code, _, err = self.run_main(["lookup", "--workspace", str(Path(self.tmp.name) / "nowhere"),
                                      "--short", "1"], FakeOpener())
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("error: "))

    def test_trello_error_exits_1_without_secrets(self):
        op = FakeOpener().add("GET", "/1/boards/B1/cards/9", 401)
        code, out, err = self.run_main(["lookup", "--workspace", str(self.ws), "--short", "9"], op)
        self.assertEqual(code, 1)
        self.assertNotIn(KEY, err + out)
        self.assertNotIn(TOKEN, err + out)


if __name__ == "__main__":
    unittest.main()
