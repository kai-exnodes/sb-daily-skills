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
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import trello_rest
from trello_rest import (API, TrelloClient, TrelloError, board_info, guess_list_mapping,
                         parse_board_ref, parse_title)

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


if __name__ == "__main__":
    unittest.main()
